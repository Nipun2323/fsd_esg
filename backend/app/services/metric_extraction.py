"""
Pull ESG figures out of the text of a company's own report.

Rule-based: each metric has patterns that only match when the words
around a number say what it is, and units are converted to the
catalogue unit. Nothing is estimated — a metric the document does not
state is omitted, not zeroed — so every extracted figure still needs a
human review before it is relied on.
"""

from __future__ import annotations

import re


def extract_metrics(document_text: str) -> dict:
    """
    Returns {values, note}. `values` holds only metrics actually found;
    absent metrics are omitted rather than zeroed.
    """
    text = document_text.strip()
    if not text:
        return {"values": {}, "note": "The document contained no readable text."}

    values = _regex_extract(text)
    return {
        "values": values,
        "note": (
            f"Pattern matching found {len(values)} metric(s). It only picks up figures "
            "stated in plain sentences, so review every figure and enter anything it missed."
        ),
    }


# Deliberately narrow: a figure is taken only when the words around it
# say what it is. A miss is better than a wrong number, so ambiguous
# phrasings are left for the user to enter by hand.
#
# Each pattern has a group `n` (the number) and, where units vary, a
# group `u` that _UNIT_SCALE converts to the metric's catalogue unit.
_N = r"(?P<n>\d[\d,]*(?:\.\d+)?|no|zero|nil|none)"
_END = r"(?![a-z0-9])"
_ENERGY = r"(?P<u>kwh|mwh|gwh|gj)" + _END
_FUEL = r"(?P<u>kilolit(?:re|er)s?|kl|lit(?:re|er)s?|l)" + _END
_WATER = r"(?P<u>kilolit(?:re|er)s?|kl|m3|m³|cubic met(?:re|er)s?|megalit(?:re|er)s?|ml)" + _END
_MASS = r"(?P<u>tonnes?|tons?|mt|t|kg)" + _END

_UNIT_SCALE: dict[str, float] = {
    "kwh": 1, "mwh": 1_000, "gwh": 1_000_000, "gj": 1 / 0.0036,       # → kWh
    "l": 1, "litre": 1, "litres": 1, "liter": 1, "liters": 1,
    "kl": 1_000, "kilolitre": 1_000, "kilolitres": 1_000,
    "kiloliter": 1_000, "kiloliters": 1_000,                            # → litres
    "m3": 1, "m³": 1, "cubic metre": 1, "cubic metres": 1,
    "cubic meter": 1, "cubic meters": 1,
    "ml": 1_000, "megalitre": 1_000, "megalitres": 1_000,
    "megaliter": 1_000, "megaliters": 1_000,                            # → kL
    "t": 1, "mt": 1, "tonne": 1, "tonnes": 1, "ton": 1, "tons": 1, "kg": 0.001,  # → t
    "crore": 10_000_000, "lakh": 100_000, "million": 1_000_000,          # → currency units
}

# Water uses kL, where "kl" and "kilolitres" are the base unit, not ×1000.
_WATER_SCALE = {**_UNIT_SCALE, "kl": 1, "kilolitre": 1, "kilolitres": 1,
                "kiloliter": 1, "kiloliters": 1}

_PATTERNS: list[tuple[str, list[str]]] = [
    ("renewable_kwh", [
        rf"renewable[^.]{{0,120}}?{_N}\s*{_ENERGY}",
        rf"{_N}\s*{_ENERGY}\s+of\s+renewable",
    ]),
    ("electricity_kwh", [
        rf"{_N}\s*{_ENERGY}\s+of\s+(?:purchased\s+)?grid\s+electricity",
        rf"grid\s+electricity[^.]{{0,80}}?{_N}\s*{_ENERGY}",
        rf"(?<!renewable )electricity\s+(?:purchased|consumed|consumption)[^.]{{0,80}}?{_N}\s*{_ENERGY}",
    ]),
    ("diesel_litres", [
        rf"diesel[^.]{{0,80}}?{_N}\s*{_FUEL}",
        rf"{_N}\s*{_FUEL}\s+of\s+diesel",
    ]),
    ("petrol_litres", [
        rf"petrol[^.]{{0,80}}?{_N}\s*{_FUEL}",
        rf"{_N}\s*{_FUEL}\s+of\s+petrol",
    ]),
    ("water_kl", [
        rf"water\s+withdraw\w*[^.]{{0,80}}?{_N}\s*{_WATER}",
        rf"{_N}\s*{_WATER}\s+of\s+water\s+(?:was\s+)?withdrawn",
    ]),
    ("water_recycled_kl", [
        rf"water\s+(?:was\s+)?(?:recycled|reused)[^.]{{0,80}}?{_N}\s*{_WATER}",
        rf"{_N}\s*{_WATER}\s+of\s+water\s+(?:was\s+|were\s+)?(?:recycled|reused)",
    ]),
    ("hazardous_waste_t", [rf"hazardous\s+waste[^.]{{0,70}}?{_N}\s*{_MASS}"]),
    ("waste_recycled_t", [
        rf"waste\s+diverted[^.]{{0,70}}?{_N}\s*{_MASS}",
        rf"{_N}\s*{_MASS}\s+(?:was\s+|were\s+)?diverted",
    ]),
    ("waste_total_t", [rf"total\s+waste[^.]{{0,70}}?{_N}\s*{_MASS}"]),
    ("employees_female", [
        rf"female\s+employees[^.]{{0,40}}?{_N}",
        rf"{_N}\s+(?:are\s+)?(?:female|women)\s+employees",
    ]),
    ("employees_total", [rf"total\s+employees[^.]{{0,40}}?{_N}"]),
    ("women_in_management_pct", [
        rf"women\s+(?:held|hold|made up|make up|constituted?|represent\w*)\s+{_N}\s*(?:%|per\s?cent)\s+of\s+(?:\w+\s+){{0,2}}management",
        rf"women\s+in\s+management[^.]{{0,40}}?{_N}\s*(?:%|per\s?cent)",
    ]),
    ("hours_worked", [
        rf"total\s+hours\s+worked[^.]{{0,40}}?{_N}",
        rf"{_N}\s+(?:person|man)[- ]hours\s+worked",
    ]),
    ("training_hours", [rf"training\s+hours[^.]{{0,70}}?{_N}"]),
    # A COUNT of injuries. A stated LTIFR is a rate and is deliberately
    # not matched: the calculator derives the rate from count and hours.
    ("ltifr", [
        rf"{_N}\s+lost[- ]time\s+injur",
        rf"lost[- ]time\s+injur\w*\s*(?:were|was|numbered|stood at|totalled|totaled|:)\s*{_N}{_END}(?!\s*(?:per|hours))",
    ]),
    ("attrition_pct", [rf"attrition[^.]{{0,40}}?{_N}\s*(?:%|per\s?cent)"]),
    ("supplier_assessed_pct", [
        rf"{_N}\s*(?:%|per\s?cent)\s+of\s+(?:\w+\s+){{0,3}}suppliers[^.]{{0,40}}assess",
        rf"suppliers[^.]{{0,60}}?assess\w*[^.]{{0,40}}?{_N}\s*(?:%|per\s?cent)",
    ]),
    ("complaints_consumer", [rf"{_N}\s+(?:consumer|customer)\s+complaints"]),
    ("data_breaches", [rf"{_N}\s+(?:data\s+privacy\s+|data\s+|cyber\s*security\s+)breach"]),
    ("csr_spend", [
        rf"(?:csr|community\s+investment)[^.]{{0,60}}?(?:inr|rs\.?|₹)\s*{_N}\s*(?P<u>crore|lakh|million)?{_END}",
    ]),
    ("board_size", [rf"board\s+compris\w*[^.]{{0,20}}?{_N}\s*(?:members|directors)"]),
    ("board_independent", [
        rf"{_N}\s+are\s+independent",
        rf"{_N}\s+independent\s+directors",
    ]),
    ("board_female", [
        rf"{_N}\s+are\s+women",
        rf"{_N}\s+women\s+directors",
    ]),
    ("corruption_cases", [rf"(?:were\s+)?{_N}\s+confirmed\s+(?:cases\s+of\s+)?corruption"]),
]

# Yes/no governance statements the fallback can recognise.
_BOOL_PATTERNS: list[tuple[str, str]] = [
    ("anti_corruption_policy", r"anti[- ]corruption\s+policy\s+is\s+in\s+force"),
    ("whistleblower_policy", r"whistleblower\s+mechanism\s+is\s+in\s+place"),
    ("grievance_mechanism", r"grievance\s+mechanism\s+(?:is\s+in\s+place|operates)"),
    ("board_esg_oversight", r"board[- ]level\s+esg\s+oversight"),
]

_ZERO_WORDS = {"no", "zero", "nil", "none"}
# Only incident counts can be stated as "no …"; elsewhere a word like
# "no" next to a label is not a measured zero.
_ZERO_OK = {"corruption_cases", "data_breaches", "complaints_consumer", "ltifr"}


def _regex_extract(text: str) -> dict[str, float]:
    # PDF text breaks lines mid-sentence; matching across those breaks
    # is the difference between finding a figure and missing it.
    # Spreadsheet and CSV rows arrive as "Label | 6 | count"; the cell
    # separators would otherwise stop a number from sitting next to its
    # label or its unit.
    low = " ".join(text.lower().replace("|", " ").split())
    out: dict[str, float] = {}
    for key, patterns in _PATTERNS:
        for pattern in patterns:
            m = re.search(pattern, low)
            if not m:
                continue
            raw = m.group("n").replace(",", "")
            if raw in _ZERO_WORDS:
                if key not in _ZERO_OK:
                    continue
                out[key] = 0.0
                break
            try:
                num = float(raw)
            except ValueError:
                continue
            unit = (m.groupdict().get("u") or "").strip()
            if unit:
                table = _WATER_SCALE if key.startswith("water") else _UNIT_SCALE
                num *= table.get(unit, 1)
            out[key] = round(num, 4)
            break
    for key, pattern in _BOOL_PATTERNS:
        if re.search(pattern, low):
            out[key] = 1.0
    return out
