"""The rule-based extractor: a miss is acceptable, a wrong number is not."""

import pytest

from app.services.metric_extraction import _regex_extract, extract_metrics


def test_units_are_converted_to_catalogue_units():
    got = _regex_extract(
        "The company purchased 18,450 MWh of grid electricity. Renewable electricity "
        "from rooftop solar contributed 6,150 MWh. Diesel consumption was 412 kL. "
        "Total water withdrawal was 1,265 ML. Total waste generated was 3,840,000 kg."
    )
    assert got["electricity_kwh"] == 18_450_000
    assert got["renewable_kwh"] == 6_150_000
    assert got["diesel_litres"] == 412_000
    assert got["water_kl"] == 1_265_000
    assert got["waste_total_t"] == 3_840


def test_gigajoules_convert_to_kwh():
    got = _regex_extract("Grid electricity consumption was 66,420 GJ in the year.")
    assert got["electricity_kwh"] == pytest.approx(18_450_000)


def test_grid_electricity_is_not_taken_from_a_renewable_line():
    got = _regex_extract(
        "Renewable electricity: 6,150 MWh. Grid electricity consumption: 18,450 MWh."
    )
    assert got["renewable_kwh"] == 6_150_000
    assert got["electricity_kwh"] == 18_450_000


def test_wrapped_pdf_lines_still_match():
    got = _regex_extract("Women held 21.4% of\nmanagement positions. There were 9 lost-time\ninjuries.")
    assert got["women_in_management_pct"] == 21.4
    assert got["ltifr"] == 9


def test_injury_count_is_never_taken_from_hours_or_a_rate():
    got = _regex_extract(
        "Lost-time injuries during the year against total hours worked of 14,860,000. "
        "LTIFR was 0.61 per million hours worked."
    )
    assert "ltifr" not in got
    assert got["hours_worked"] == 14_860_000


def test_no_means_zero_only_for_incident_counts():
    got = _regex_extract(
        "There were no confirmed corruption incidents. Total employees: no change on last year."
    )
    assert got["corruption_cases"] == 0
    assert "employees_total" not in got


def test_currency_multipliers():
    assert _regex_extract("CSR expenditure was INR 4.2 crore.")["csr_spend"] == 42_000_000


def test_extract_metrics_reports_what_it_found():
    out = extract_metrics("Total employees: 6,420. Nothing else is stated.")
    assert out["values"] == {"employees_total": 6420.0}
    assert "found 1 metric" in out["note"]
    assert extract_metrics("   ")["values"] == {}


def test_spreadsheet_rows_match_like_sentences():
    # How extract.py renders XLSX/CSV rows: cells joined by " | ".
    got = _regex_extract(
        "Metric | FY2025 | Unit\n"
        "Lost-time injuries: | 6 | count\n"
        "Women in management | 24 | %\n"
        "Grid electricity purchased | 12,480,000 | kWh"
    )
    assert got["ltifr"] == 6
    assert got["women_in_management_pct"] == 24
    assert got["electricity_kwh"] == 12_480_000
