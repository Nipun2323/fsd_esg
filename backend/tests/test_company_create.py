"""Adding a company by hand: admins only, and no second copy of one that exists."""

import uuid

from fastapi.testclient import TestClient

from app.auth import create_access_token, hash_password
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import User


def _token(is_admin: bool) -> str:
    Base.metadata.create_all(engine)
    db = SessionLocal()
    try:
        u = User(username=f"u-{uuid.uuid4().hex[:8]}", password_hash=hash_password("pw12345"),
                 is_admin=is_admin)
        db.add(u)
        db.commit()
        db.refresh(u)
        return create_access_token(u)
    finally:
        db.close()


def test_admin_adds_a_company_once():
    client = TestClient(app)
    h = {"Authorization": f"Bearer {_token(True)}"}
    name = f"Test Mills {uuid.uuid4().hex[:6]}"
    r = client.post("/api/companies", json={"name": f"  {name} ", "industry": "Textiles"}, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["name"] == name

    again = client.post("/api/companies", json={"name": name.upper()}, headers=h)
    assert again.status_code == 409
    assert "already exists" in again.json()["detail"]


def test_company_account_cannot_add_companies():
    client = TestClient(app)
    h = {"Authorization": f"Bearer {_token(False)}"}
    assert client.post("/api/companies", json={"name": "Anything Ltd"}, headers=h).status_code == 403
