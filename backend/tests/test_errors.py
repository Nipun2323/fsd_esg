from fastapi.testclient import TestClient

from app.main import app


@app.get("/api/_test_boom")
def _boom():
    raise RuntimeError("boom")


def test_server_error_keeps_cors_headers():
    # Without CORS headers the browser hides a 500 as a network failure.
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/api/_test_boom", headers={"Origin": "http://localhost:5173"})
    assert r.status_code == 500
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "Server error" in r.json()["detail"]
