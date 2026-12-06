"""A fresh database gets the bundled companies with no manual step."""

from sqlalchemy import func, select

from app.database import SessionLocal
from app.models import Company, CompanyRating
from app.services.company_import import import_if_empty


def test_empty_database_is_filled_once():
    # conftest ran the startup import on the empty test database.
    db = SessionLocal()
    try:
        companies = db.scalar(select(func.count()).select_from(Company))
        rated = db.scalar(select(func.count()).select_from(CompanyRating))
        tesla = db.scalar(select(Company).where(Company.ticker == "TSLA"))
    finally:
        db.close()
    assert companies >= 722 and rated >= 722
    assert tesla is not None and tesla.name == "Tesla Inc"
    assert import_if_empty() == 0  # never runs twice


def test_partly_loaded_database_is_completed():
    # A database holding some companies but not the dataset (e.g. one added
    # by hand before the import existed) must still get the rest.
    db = SessionLocal()
    try:
        tesla = db.scalar(select(Company).where(Company.ticker == "TSLA"))
        db.delete(tesla)
        db.commit()
        db.add(Company(name="Hand Added Ltd"))
        db.commit()
    finally:
        db.close()
    assert import_if_empty() > 0
    db = SessionLocal()
    try:
        tesla = db.scalar(select(Company).where(Company.ticker == "TSLA"))
        assert tesla is not None and tesla.rating is not None
    finally:
        db.close()
    assert import_if_empty() == 0
