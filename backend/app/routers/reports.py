from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.auth import ensure_company_access, get_current_user
from app.database import get_db
from app.models import Company, EsgDataset, Report, User
from app.schemas import Framework, ReportOut, SectionKey, SectionSaveIn
from app.services.narrative import SECTION_TITLES, compose
from app.services.pdf_service import build_report_pdf

router = APIRouter(prefix="/api/reports", tags=["reports"])

_ORDER: list[str] = list(SECTION_TITLES)


def _blank_section(key: str) -> dict:
    return {
        "key": key, "title": SECTION_TITLES[key], "body": "",
        "edited": False, "generatedAt": None, "groundedIn": [],
    }


def _blank_sections() -> list[dict]:
    return [_blank_section(k) for k in _ORDER]


def _reconcile(report: Report) -> bool:
    """
    Bring a stored report up to the current section list.

    A report saved before a section was added would otherwise never gain
    it, and generating that section would silently do nothing. Returns
    True when the report changed.
    """
    existing = {s["key"]: dict(s) for s in (report.sections or [])}
    rebuilt = []
    for key in _ORDER:
        sec = existing.get(key) or _blank_section(key)
        sec["title"] = SECTION_TITLES[key]
        sec.pop("usedAi", None)  # left over from when a model could draft sections
        rebuilt.append(sec)
    if rebuilt != list(report.sections or []):
        report.sections = rebuilt
        return True
    return False


def _values(db: Session, company_id: int, year: int) -> tuple[dict, dict | None]:
    rows = db.scalars(
        select(EsgDataset).where(
            EsgDataset.company_id == company_id, EsgDataset.year.in_([year, year - 1])
        )
    ).all()
    by_year = {r.year: r.values for r in rows}
    return by_year.get(year, {}), by_year.get(year - 1)


def _company_ctx(company: Company, year: int) -> dict:
    return {
        "name": company.name,
        "sector": company.industry,
        "employees": company.employees,
        "year": year,
    }


@router.get("", response_model=ReportOut)
def get_or_create(
    companyId: int = Query(...),
    year: int = Query(...),
    framework: Framework = Query(default="BRSR"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ReportOut:
    ensure_company_access(user, companyId)
    if db.get(Company, companyId) is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return _out(_get_or_create(db, companyId, year, framework))


def _get_or_create(db: Session, companyId: int, year: int, framework: str) -> Report:
    report = db.scalar(
        select(Report).where(
            Report.company_id == companyId,
            Report.year == year,
            Report.framework == framework,
        )
    )
    if report is None:
        report = Report(
            company_id=companyId, year=year, framework=framework, sections=_blank_sections()
        )
        db.add(report)
        db.commit()
        db.refresh(report)
    elif _reconcile(report):
        db.commit()
        db.refresh(report)
    return report


def _out(r: Report) -> ReportOut:
    return ReportOut(
        id=r.id, companyId=r.company_id, year=r.year, framework=r.framework,
        status=r.status, sections=r.sections, createdAt=r.created_at, updatedAt=r.updated_at,
    )


@router.post("/{report_id}/sections/{section}/generate", response_model=ReportOut)
def generate(
    report_id: int,
    section: SectionKey,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ReportOut:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    ensure_company_access(user, report.company_id)

    _reconcile(report)
    company = db.scalar(
        select(Company).options(selectinload(Company.rating)).where(Company.id == report.company_id)
    )
    values, previous = _values(db, report.company_id, report.year)

    result = compose(
        section, _company_ctx(company, report.year), values, previous, report.framework
    )

    sections = [dict(s) for s in report.sections]
    for s in sections:
        if s["key"] == section:
            s.update({
                "body": result["body"],
                "groundedIn": result["groundedIn"],
                "generatedAt": datetime.now(timezone.utc).isoformat(),
                "edited": False,
            })
    report.sections = sections
    db.commit()
    db.refresh(report)
    return _out(report)


@router.put("/{report_id}/sections/{section}", response_model=ReportOut)
def save_section(
    report_id: int,
    section: SectionKey,
    payload: SectionSaveIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ReportOut:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    ensure_company_access(user, report.company_id)

    sections = [dict(s) for s in report.sections]
    for s in sections:
        if s["key"] == section:
            s["body"] = payload.body
            s["edited"] = True
    report.sections = sections
    db.commit()
    db.refresh(report)
    return _out(report)


@router.post("/{report_id}/export")
def export_pdf(
    report_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Report not found")
    ensure_company_access(user, report.company_id)
    company = db.scalar(
        select(Company).options(selectinload(Company.rating)).where(Company.id == report.company_id)
    )
    return _render_pdf(db, report, company)


def _render_pdf(db: Session, report: Report, company: Company) -> Response:
    values, _ = _values(db, report.company_id, report.year)

    # Multi-year series for the emissions chart.
    history = []
    for ds in db.scalars(
        select(EsgDataset)
        .where(EsgDataset.company_id == report.company_id)
        .order_by(EsgDataset.year)
    ).all():
        from app.services.calculator import calculate

        g = {c["key"]: c["value"] for c in calculate(ds.values)}
        if g.get("scope1") is None and g.get("scope2") is None:
            continue
        history.append({
            "year": ds.year,
            "scope1": round(g.get("scope1") or 0, 1),
            "scope2": round(g.get("scope2") or 0, 1),
        })

    rating = None
    if company.rating:
        r = company.rating
        rating = {
            f"{p}_{f}": getattr(r, f"{p}_{f}")
            for p in ("environment", "social", "governance", "total")
            for f in ("score", "grade", "level", "percentile")
        }
        rating["total_grade"] = r.total_grade
        rating["total_percentile"] = r.total_percentile

    pdf = build_report_pdf(
        company={
            "name": company.name,
            "industry": company.industry,
            "ticker": company.ticker,
        },
        year=report.year,
        framework=report.framework,
        sections=report.sections,
        values=values,
        rating=rating,
        history=history,
    )
    filename = f"{_slug(company.name)}-{report.year}-{report.framework.lower()}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")


@router.post("/auto")
def make_report(
    companyId: int = Query(...),
    year: int = Query(...),
    framework: Framework = Query(default="BRSR"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """
    One click from the dashboard to a PDF, for any company.

    With figures on record: the full BRSR/CSRD report, every section drafted
    from those figures (sections someone has edited by hand are kept). For a
    requested year with no figures, the latest year that has them is used.

    With only an imported rating: a ratings profile — grades, percentiles,
    industry rank and peers — and what a full report would still need.
    """
    ensure_company_access(user, companyId)
    company = db.scalar(
        select(Company).options(selectinload(Company.rating)).where(Company.id == companyId)
    )
    if company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    years = sorted(db.scalars(
        select(EsgDataset.year).where(EsgDataset.company_id == companyId)
    ).all())
    if years:
        target = year if year in years else years[-1]
        report = _get_or_create(db, companyId, target, framework)
        values, previous = _values(db, companyId, target)
        ctx = _company_ctx(company, target)
        sections = [dict(s) for s in report.sections]
        now = datetime.now(timezone.utc).isoformat()
        for s in sections:
            if s.get("edited") and s.get("body"):
                continue
            result = compose(s["key"], ctx, values, previous, framework)
            s.update({"body": result["body"], "groundedIn": result["groundedIn"],
                      "generatedAt": now, "edited": False})
        report.sections = sections
        db.commit()
        db.refresh(report)
        return _render_pdf(db, report, company)

    if company.rating is None:
        raise HTTPException(
            status_code=422,
            detail=(
                f"There is nothing to report on for {company.name} yet: it has no ESG "
                "figures and no imported rating. Enter its figures on Data entry, or "
                "upload its annual or sustainability report, then try again."
            ),
        )

    from app.services.assistant import Universe, rating_dict
    from app.services.pdf_service import build_rating_pdf

    uni = Universe(db)
    key = uni.peer_industry(company)
    group = [c for c in uni.peers(company) if c.rating]
    pillars = ("environment", "social", "governance", "total")
    peers = [
        {
            "id": c.id, "name": c.name, "ticker": c.ticker,
            "scores": {p: getattr(c.rating, f"{p}_score") for p in pillars},
            "grades": {p: getattr(c.rating, f"{p}_grade") for p in pillars},
        }
        for c in group
    ]
    pdf = build_rating_pdf(
        company={
            "id": company.id, "name": company.name,
            "ticker": (company.ticker or "").upper() or None,
            "exchange": company.exchange,
        },
        rating=rating_dict(company),
        peers=peers,
        industry=uni.industry_display.get(key) if key else (company.industry or None),
        rated_total=sum(1 for c in uni.companies if c.rating),
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition":
                 f'attachment; filename="{_slug(company.name)}-esg-ratings-profile.pdf"'},
    )
