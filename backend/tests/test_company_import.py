"""A fresh database gets the bundled companies with no manual step."""

from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Company, CompanyRating
from app.services.company_import import import_if_empty


def test_empty_database_is_filled_once():
    first = import_if_empty()
    db = SessionLocal()
    try:
        companies = db.scalar(select(func.count()).select_from(Company))
        rated = db.scalar(select(func.count()).select_from(CompanyRating))
        tesla = db.scalar(select(Company).where(Company.ticker == "TSLA"))
    finally:
        db.close()
    assert companies >= 722 and rated >= 722
    assert first in (0, 722)  # 0 if another test already filled it
    assert tesla is not None and tesla.name == "Tesla Inc"
    assert import_if_empty() == 0  # never runs twice
