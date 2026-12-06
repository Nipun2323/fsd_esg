import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.auth import seed_default_admin
from app.config import settings
from app.database import Base, SessionLocal, engine
from app.routers import auth, chat, companies, meta, reports, uploads

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("esg")

app = FastAPI(
    title="Verdant ESG API",
    version="1.0.0",
    description=(
        "Backend for ESG reporting against India's BRSR and the EU's CSRD/ESRS. "
        "Interactive docs at /docs."
    ),
)



@app.middleware("http")
async def _errors_as_json(request: Request, call_next):
    """
    Turn an unhandled error into a JSON 500 that still carries CORS headers.

    Registered before CORSMiddleware, so it sits inside it. Without it the
    500 comes from the outermost layer with no CORS headers, the browser
    blocks it, and the frontend reports "Could not reach the API" for what
    is really a server bug.
    """
    try:
        return await call_next(request)
    except Exception:  # noqa: BLE001
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "Server error. The backend log has the details."},
        )


# A literal "*" in allow_origins is not usable together with
# allow_credentials: Starlette then sends `Access-Control-Allow-Origin: *`
# alongside `Access-Control-Allow-Credentials: true`, and browsers reject
# that pair, so every cross-origin request fails. Matching on a regex makes
# Starlette echo the caller's origin instead, which is valid.
_origins = settings.cors_origin_list
if "*" in _origins:
    log.warning(
        "CORS_ORIGINS is '*' — every origin is accepted. Set it to the "
        "frontend's exact origin before this is public."
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

for r in (auth.router, companies.router, uploads.router, reports.router, chat.router, meta.router):
    app.include_router(r)


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        seed_default_admin(db)
    finally:
        db.close()

    if settings.import_companies_if_empty:
        from app.services.company_import import import_if_empty

        import_if_empty()

    log.info("Database: %s", settings.database_url.split("://")[0])


@app.get("/api/health")
def health() -> dict:
    # The company count makes "search finds nothing" diagnosable from a
    # browser: 0 here means the dataset never loaded.
    from sqlalchemy import func, select

    from app.database import SessionLocal
    from app.models import Company

    db = SessionLocal()
    try:
        companies = db.scalar(select(func.count()).select_from(Company))
    except Exception:  # noqa: BLE001
        companies = None
    finally:
        db.close()
    return {
        "status": "ok",
        "database": settings.database_url.split("://")[0],
        "companies": companies,
    }
