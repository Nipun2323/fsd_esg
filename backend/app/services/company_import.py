"""
Load the ESG ratings dataset into the database.

The API runs this by itself on startup whenever the dataset is not
fully loaded (see `import_if_empty`). To refresh or load another file by hand:
    python -m scripts.import_companies [path/to/data.csv]

Idempotent: re-running updates existing rows (matched on ticker, then
name) instead of duplicating them.

The importer auto-detects two layouts:

  "graded"  ticker,name,...,environment_score,social_score,governance_score,...
            The Kaggle public-company ESG ratings dataset.

  "risk"    domain;name;ticker;...;esg;Controversies.*;sdg.*
            The semicolon-delimited ESG risk dataset.

Neither contains activity data — no kWh, water, waste or headcount — so
nothing imported here feeds the emissions calculator. Those figures come
from a report uploaded against a company.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path

from sqlalchemy import func, select

from app.database import Base, SessionLocal, engine
from app.models import Company, CompanyRating

log = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "companies.csv"


def _sniff(path: Path) -> tuple[str, str]:
    """Returns (layout, delimiter)."""
    header = path.open(encoding="utf-8", errors="replace").readline()
    if "environment_score" in header:
        return "graded", ","
    if header.count(";") > header.count(","):
        return "risk", ";"
    return "graded", ","


def _num(raw: str | None) -> float | None:
    if raw is None:
        return None
    raw = raw.strip()
    if raw in ("", "null", "NA", "N/A", "-"):
        return None
    try:
        return float(raw.replace(",", ""))
    except ValueError:
        return None


def _percentiles(values: list[float | None]) -> list[float | None]:
    """Rank each value within the set, 0-100. Higher score -> higher percentile."""
    present = sorted(v for v in values if v is not None)
    if not present:
        return [None] * len(values)
    out = []
    for v in values:
        if v is None:
            out.append(None)
            continue
        below = sum(1 for p in present if p < v)
        equal = sum(1 for p in present if p == v)
        out.append(round((below + equal / 2) / len(present) * 100, 1))
    return out


def _read(path: Path) -> tuple[list[dict], str]:
    layout, delim = _sniff(path)
    with path.open(newline="", encoding="utf-8", errors="replace") as fh:
        rows = list(csv.DictReader(fh, delimiter=delim))
    return rows, layout


def _company_fields(row: dict, layout: str) -> dict:
    if layout == "graded":
        return {
            "name": (row.get("name") or "").strip(),
            "ticker": (row.get("ticker") or "").strip().upper() or None,
            "industry": (row.get("industry") or "").strip() or None,
            "exchange": (row.get("exchange") or "").strip() or None,
            "currency": (row.get("currency") or "USD").strip() or "USD",
            "logo_url": (row.get("logo") or "").strip() or None,
            "web_url": (row.get("weburl") or "").strip() or None,
            "cik": (row.get("cik") or "").strip() or None,
        }
    return {
        "name": (row.get("name") or "").strip(),
        "ticker": (row.get("ticker") or "").strip().upper() or None,
        "industry": (row.get("industry") or "").strip() or None,
        "web_url": (f"https://{row['domain'].strip()}" if row.get("domain") else None),
        "employees": int(e) if (e := _num(row.get("employees"))) else None,
        "currency": "USD",
    }


def run(path: Path = DEFAULT_PATH) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"No such file: {path}")

    Base.metadata.create_all(engine)
    rows, layout = _read(path)
    rows = [r for r in rows if (r.get("name") or "").strip()]
    log.info("%s: %d rows, layout '%s'", path.name, len(rows), layout)

    # Percentiles need the whole set, so compute them before the row loop.
    if layout == "graded":
        cols = ("environment_score", "social_score", "governance_score", "total_score")
        pct = {c: _percentiles([_num(r.get(c)) for r in rows]) for c in cols}
    else:
        pct = {}

    created = updated = 0
    db = SessionLocal()
    try:
        for i, row in enumerate(rows):
            fields = _company_fields(row, layout)
            if not fields["name"]:
                continue

            company = None
            if fields.get("ticker"):
                company = db.scalar(select(Company).where(Company.ticker == fields["ticker"]))
            if company is None:
                company = db.scalar(select(Company).where(Company.name == fields["name"]))

            if company is None:
                company = Company(**fields)
                db.add(company)
                created += 1
            else:
                for k, v in fields.items():
                    if v is not None:
                        setattr(company, k, v)
                updated += 1
            db.flush()

            if layout != "graded":
                continue

            rating = company.rating or CompanyRating(company_id=company.id)
            for pillar in ("environment", "social", "governance", "total"):
                setattr(rating, f"{pillar}_score", _num(row.get(f"{pillar}_score")))
                setattr(rating, f"{pillar}_grade", (row.get(f"{pillar}_grade") or "").strip() or None)
                setattr(rating, f"{pillar}_level", (row.get(f"{pillar}_level") or "").strip() or None)
                setattr(rating, f"{pillar}_percentile", pct[f"{pillar}_score"][i])
            rating.last_processing_date = (row.get("last_processing_date") or "").strip() or None
            if rating.company_id is None:
                rating.company_id = company.id
            db.add(rating)

            if (i + 1) % 200 == 0:
                db.commit()
                log.info("  …%d/%d", i + 1, len(rows))

        db.commit()
    finally:
        db.close()

    result = {"file": str(path), "layout": layout, "rows": len(rows),
              "created": created, "updated": updated}
    log.info("Done: %d created, %d updated.", created, updated)
    return result


def import_if_empty(path: Path = DEFAULT_PATH) -> int:
    """
    Load the bundled dataset unless it is already fully loaded.

    "Fully loaded" means at least as many rated companies as the file has
    rows. Checking for an empty table was not enough: a database that
    already held one hand-added company never got the dataset at all.

    Returns the number of companies created or updated (0 when nothing
    was needed). Never raises: a failed import is logged and the API
    still starts.
    """
    Base.metadata.create_all(engine)
    try:
        if not path.exists():
            log.warning("No company dataset at %s; skipping the import.", path)
            return 0
        rows, _ = _read(path)
        expected = sum(1 for r in rows if (r.get("name") or "").strip())
        db = SessionLocal()
        try:
            rated = db.scalar(select(func.count()).select_from(CompanyRating)) or 0
        finally:
            db.close()
        if rated >= expected:
            return 0
        log.info(
            "%d of %d companies from the dataset are loaded: importing the rest (one-off).",
            rated, expected,
        )
        result = run(path)
        return result["created"] + result["updated"]
    except Exception:  # noqa: BLE001
        log.exception("Company import failed; the API will start without the dataset.")
        return 0
