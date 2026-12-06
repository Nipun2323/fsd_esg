"""The app no longer calls a language model; nothing should reach for one."""

from fastapi.testclient import TestClient

from app.main import app


def test_health_has_no_ai_block():
    body = TestClient(app).get("/api/health").json()
    assert body["status"] == "ok"
    assert "ai" not in body


def test_ai_status_route_is_gone():
    assert TestClient(app).get("/api/meta/ai").status_code == 404
