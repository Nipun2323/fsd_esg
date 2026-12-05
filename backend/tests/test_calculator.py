"""Hand-checked arithmetic for the derived metrics BRSR and ESRS report on."""

import pytest

from app.services.calculator import (
    DIESEL_KWH_PER_LITRE,
    PETROL_KWH_PER_LITRE,
    calculate,
    score_pillars,
)

VALUES = {
    "electricity_kwh": 18_450_000, "renewable_kwh": 6_150_000,
    "diesel_litres": 412_000, "petrol_litres": 38_500,
    "employees_total": 6_420, "employees_female": 2_310,
    "ltifr": 9, "hours_worked": 14_860_000,
}


def by_key(values):
    return {c["key"]: c for c in calculate(values)}


def test_scopes_use_cea_and_defra_factors():
    c = by_key(VALUES)
    assert c["scope2"]["value"] == pytest.approx(18_450_000 * 0.727 / 1000, abs=0.01)
    assert c["scope1"]["value"] == pytest.approx((412_000 * 2.68 + 38_500 * 2.31) / 1000, abs=0.01)
    assert c["totalCo2"]["basis"] == "Scope 1 + Scope 2 (location-based)"


def test_total_energy_includes_fuel():
    fuel = 412_000 * DIESEL_KWH_PER_LITRE + 38_500 * PETROL_KWH_PER_LITRE
    total = 18_450_000 + 6_150_000 + fuel
    c = by_key(VALUES)
    assert c["totalEnergy"]["value"] == pytest.approx(total, abs=0.01)
    assert c["renewableShare"]["value"] == pytest.approx(6_150_000 / total * 100, abs=0.01)


def test_ltifr_is_per_million_hours():
    assert by_key(VALUES)["ltifr"]["value"] == pytest.approx(9e6 / 14_860_000, abs=0.01)


def test_partial_totals_say_what_is_missing():
    c = by_key({"petrol_litres": 38_500})
    assert c["totalCo2"]["basis"].startswith("Scope 1 only")
    assert c["scope1"]["basis"] == "Petrol only — diesel not reported"


def test_no_data_scores_zero():
    assert [s["value"] for s in score_pillars({})] == [0, 0, 0]
