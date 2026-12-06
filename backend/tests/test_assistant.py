"""The keyless assistant: each kind of question reaches the right answer."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Company, EsgDataset
from app.services.assistant import answer, metric_keys_in, _norm

FY25 = {
    "electricity_kwh": 18_450_000, "renewable_kwh": 5_200_000, "diesel_litres": 410_000,
    "petrol_litres": 40_000, "water_kl": 1_265_000, "water_recycled_kl": 405_000,
    "waste_total_t": 3_840, "waste_recycled_t": 2_612, "hazardous_waste_t": 118,
    "employees_total": 6_420, "employees_female": 2_311, "women_in_management_pct": 22,
    "training_hours": 96_300, "ltifr": 9, "hours_worked": 14_760_000, "attrition_pct": 14,
    "csr_spend": 42_500_000, "complaints_consumer": 37, "supplier_assessed_pct": 61,
    "board_size": 11, "board_female": 3, "board_independent": 6,
    "anti_corruption_policy": 1, "whistleblower_policy": 1, "grievance_mechanism": 1,
    "corruption_cases": 0, "data_breaches": 1, "board_esg_oversight": 0,
}
FY24 = {**FY25, "electricity_kwh": 19_900_000, "renewable_kwh": 3_100_000, "ltifr": 14}


@pytest.fixture(scope="module")
def db():
    Base.metadata.create_all(engine)
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture(scope="module")
def mills(db):
    c = Company(name=f"Assistant Test Mills {uuid.uuid4().hex[:6]}", industry="Textiles",
                country="India", currency="INR", employees=6420)
    db.add(c)
    db.flush()
    db.add_all([
        EsgDataset(company_id=c.id, year=2025, values=FY25),
        EsgDataset(company_id=c.id, year=2024, values=FY24),
    ])
    db.commit()
    return c


def ask(db, q, company=None):
    return answer(db, q, company, 2025)


def test_specific_phrase_beats_the_generic_group():
    assert metric_keys_in(_norm("What is our hazardous waste?")) == ["m:hazardous_waste_t"]
    water = metric_keys_in(_norm("How much water did we withdraw?"))
    assert water[0] == "m:water_kl" and "m:water_recycled_kl" not in water


def test_metric_lookups(db, mills):
    r = ask(db, "How much water did we withdraw?", mills)
    assert "Water withdrawn: 1.26M kL" in r["content"]
    assert ask(db, "How many employees do we have?", mills)["citations"] == ["employees_total"]
    assert "42.50M INR" in ask(db, "What is our CSR spend?", mills)["content"]
    r = ask(db, "What is our LTIFR?", mills)
    assert "0.61 per 1M hours" in r["content"]
    assert "improvement" in r["content"]  # 14 injuries last year, 9 this year


def test_missing_figure_says_so(db):
    c = Company(name=f"Sparse Co {uuid.uuid4().hex[:6]}")
    db.add(c)
    db.flush()
    db.add(EsgDataset(company_id=c.id, year=2025, values={"employees_total": 50}))
    db.commit()
    r = ask(db, "What is our water withdrawal?", c)
    assert "not entered" in r["content"]


def test_definitions(db, mills):
    r = ask(db, "What is Scope 3?", mills)
    assert "15 categories" in r["content"] and "does not calculate Scope 3" in r["content"]
    r = ask(db, "What is our Scope 1?", mills)
    # The company's own figure first, then what the term means.
    assert r["content"].index("Scope 1 emissions:") < r["content"].index("direct emissions")
    assert "impact" in ask(db, "Explain double materiality")["content"]


def test_named_company_rating_and_peers(db, mills):
    r = ask(db, "What is Tesla's social score?", mills)
    assert r["companyName"].startswith("Tesla")
    assert "Social:" in r["content"] and "Environmental:" not in r["content"]
    r = ask(db, "Which company has the best ESG rating in Automobiles?")
    assert "Automobiles" in r["content"] and "Tesla" in r["content"]
    # A hand-typed "Textiles" finds the dataset's textiles group.
    assert "Textiles Apparel" in ask(db, "How do we compare to peers in our industry?", mills)["content"]


def test_compare_two_companies(db):
    r = ask(db, "Compare Apple and Microsoft")
    assert "Apple Inc vs Microsoft Corp" in r["content"]


def test_common_word_is_not_a_company(db, mills):
    # "target" and "waste management" are company names in the dataset.
    r = ask(db, "what target should we set for waste management?", mills)
    assert r["companyId"] == mills.id


def test_advice_trend_gaps_draft(db, mills):
    r = ask(db, "What should we improve first?", mills)
    assert "board-level ESG oversight" in r["content"]
    r = ask(db, "How did we change since last year?", mills)
    assert "FY 2024 → FY 2025" in r["content"] and "Renewable energy share" in r["content"]
    assert "Nothing is missing" in ask(db, "What data are we missing?", mills)["content"]
    r = ask(db, "Draft an executive summary", mills)
    assert r["content"].startswith("**Executive summary**")


def test_unknown_question_gets_overview_not_a_dead_end(db, mills):
    r = ask(db, "What's the weather like?", mills)
    assert "overview" in r["content"] and "readiness" in r["content"]


def test_chat_endpoint(db, mills):
    from tests.test_company_create import _token

    client = TestClient(app)
    h = {"Authorization": f"Bearer {_token(True)}"}
    r = client.post(
        "/api/assistant/chat",
        json={"companyId": mills.id, "year": 2025,
              "messages": [{"role": "user", "content": "What is our hazardous waste?"}]},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert "Hazardous waste: 118 t" in body["content"]
    assert body["companyId"] == mills.id


def test_make_report_for_any_company(db, mills):
    """One click: full report with figures, ratings profile with only a rating."""
    from tests.test_company_create import _token

    client = TestClient(app)
    h = {"Authorization": f"Bearer {_token(True)}"}

    full = client.post(f"/api/reports/auto?companyId={mills.id}&year=2025&framework=BRSR", headers=h)
    assert full.status_code == 200 and full.content[:5] == b"%PDF-"
    assert "-2025-brsr.pdf" in full.headers["content-disposition"]
    report = client.get(f"/api/reports?companyId={mills.id}&year=2025&framework=BRSR", headers=h).json()
    assert all(s["body"] for s in report["sections"])  # every section drafted

    tesla = db.query(Company).filter(Company.ticker == "TSLA").one()
    prof = client.post(f"/api/reports/auto?companyId={tesla.id}&year=2025&framework=BRSR", headers=h)
    assert prof.status_code == 200 and prof.content[:5] == b"%PDF-"
    assert "esg-ratings-profile.pdf" in prof.headers["content-disposition"]

    bare = Company(name=f"Nothing Yet Ltd {uuid.uuid4().hex[:6]}")
    db.add(bare)
    db.commit()
    none = client.post(f"/api/reports/auto?companyId={bare.id}&year=2025&framework=BRSR", headers=h)
    assert none.status_code == 422 and "Data entry" in none.json()["detail"]
