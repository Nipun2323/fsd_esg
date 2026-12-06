from app.config import Settings


def test_blank_secret_key_is_replaced(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "")
    assert len(Settings(_env_file=None).secret_key) >= 32


def test_set_secret_key_is_kept(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    assert Settings(_env_file=None).secret_key == "x" * 40
