import pytest

from app.services.company_import import import_if_empty


@pytest.fixture(scope="session", autouse=True)
def _companies_loaded():
    """Mirror API startup: a fresh test database gets the bundled companies."""
    import_if_empty()
