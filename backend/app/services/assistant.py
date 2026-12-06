"""
The ESG assistant: answers questions about a company without a language model.

Every answer is assembled from data the app already holds:

* the figures saved for the company (Data entry or an uploaded report),
  plus the metrics calculated from them;
* the imported third-party ESG rating for each of the ~700 listed
  companies, used for peer and industry comparisons;
* a fixed glossary of ESG terms and the app's own methodology.

A question is matched against those sources by phrase, not understood the
way a language model would understand it. The trade-off is deliberate: an
answer can be traced to a number or a written definition, and a figure
that has not been entered is reported as missing rather than estimated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.catalogue import (
    BRSR_CORE_ATTRIBUTES,
    EMISSION_FACTORS,
    ESRS_STANDARDS,
    METRICS,
    METRICS_BY_KEY,
    NGRBC_PRINCIPLES,
)
from app.models import Company, EsgDataset
from app.services import compliance
from app.services.calculator import (
    calculate,
    find_gaps,
    format_value,
    overall_score,
    score_pillars,
)
from app.services.narrative import SECTION_TITLES, compose

MAX_TOPICS = 3

# ---------------------------------------------------------------------------
# Subjects: a company plus the figures saved for it
# ---------------------------------------------------------------------------


@dataclass
class Subject:
    company: Company
    values: dict = field(default_factory=dict)
    previous: dict | None = None
    year: int | None = None
    years: list[int] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.company.name

    @property
    def has_data(self) -> bool:
        return bool(self.values)

    def calc(self) -> dict[str, dict]:
        return {c["key"]: c for c in calculate(self.values, self.previous)}

    def ctx(self) -> dict:
        """The plain dict that `narrative.compose` expects."""
        return {
            "name": self.company.name,
            "sector": self.company.industry,
            "employees": self.company.employees,
            "year": self.year,
            "rating": rating_dict(self.company),
        }


def load_subject(db: Session, company: Company, year: int | None) -> Subject:
    rows = db.scalars(
        select(EsgDataset).where(EsgDataset.company_id == company.id).order_by(EsgDataset.year)
    ).all()
    by_year = {r.year: r.values or {} for r in rows}
    if not by_year:
        return Subject(company=company, year=year, years=[])
    target = year if year in by_year else max(by_year)
    return Subject(
        company=company,
        values=by_year[target],
        previous=by_year.get(target - 1),
        year=target,
        years=sorted(by_year),
    )


def rating_dict(company: Company) -> dict:
    r = company.rating
    if not r:
        return {}
    out = {}
    for p in ("environment", "social", "governance", "total"):
        out[p] = {
            "score": getattr(r, f"{p}_score"),
            "grade": getattr(r, f"{p}_grade"),
            "level": getattr(r, f"{p}_level"),
            "percentile": getattr(r, f"{p}_percentile"),
        }
    out["as_of"] = r.last_processing_date
    return out


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def _norm(text: str) -> str:
    t = text.lower().replace("’", "'").replace("co₂", "co2").replace("&", " and ")
    t = re.sub(r"[-_/]", " ", t)
    t = re.sub(r"[^a-z0-9%'. ]", " ", t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


def _has(q: str, *phrases: str) -> bool:
    """Whole-word phrase test on a `_norm`-ed question (a trailing s is allowed)."""
    return any(re.search(rf"(?<![a-z0-9]){re.escape(p)}s?(?![a-z0-9])", q) for p in phrases)


def _rx(q: str, pattern: str) -> bool:
    return re.search(pattern, q) is not None


def _fmt(value: float, unit: str) -> str:
    if unit == "%":
        return format_value(value, unit)
    if unit == "yes/no":
        return "Yes" if value == 1 else "No"
    if unit == "currency":
        return format_value(value, "")
    if unit in ("count", "headcount", "members"):
        return format_value(value, "")
    return f"{format_value(value, unit)} {unit}"


def _change(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None or prev == 0:
        return None
    return (cur - prev) / abs(prev) * 100


def _change_text(cur, prev, lower_is_better: bool | None = None) -> str:
    d = _change(cur, prev)
    if d is None:
        return ""
    if abs(d) < 0.5:
        return " — unchanged on last year"
    direction = "up" if d > 0 else "down"
    verdict = ""
    if lower_is_better is not None:
        good = (d < 0) if lower_is_better else (d > 0)
        verdict = ", an improvement" if good else ", a deterioration"
    return f" — {direction} {abs(d):.1f}% on last year{verdict}"


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v


PILLARS = {
    "environment": ("Environmental", "E"),
    "social": ("Social", "S"),
    "governance": ("Governance", "G"),
    "total": ("Overall", None),
}


def _pillar_in(q: str) -> str | None:
    if _rx(q, r" (environment(al)?|climate|green|planet|e pillar) "):
        return "environment"
    if _rx(q, r" (social|people|s pillar) "):
        return "social"
    if _rx(q, r" (governance|g pillar) "):
        return "governance"
    return None


def _self_ref(q: str) -> bool:
    return _rx(q, r" (we|our|ours|us|i|my|this company|the company) ")


# ---------------------------------------------------------------------------
# Metric vocabulary
# ---------------------------------------------------------------------------

# "m:" is a figure as entered; "c:" is calculated from them. The two
# namespaces matter because "ltifr" names both: the injury count entered
# and the rate calculated from it.
_EMISSIONS = ["c:totalCo2", "c:scope1", "c:scope2", "c:intensityPerEmployee"]
_ENERGY = ["c:totalEnergy", "m:electricity_kwh", "m:renewable_kwh", "c:renewableShare"]
_WATER = ["m:water_kl", "m:water_recycled_kl", "c:waterIntensity", "c:waterRecycledShare"]
_WASTE = ["m:waste_total_t", "m:waste_recycled_t", "m:hazardous_waste_t", "c:wasteDivertedShare"]
_BOARD = ["m:board_size", "m:board_independent", "m:board_female",
          "c:boardIndependence", "c:boardDiversity", "m:board_esg_oversight"]
_POLICIES = ["m:anti_corruption_policy", "m:whistleblower_policy",
             "m:grievance_mechanism", "m:board_esg_oversight"]

_VOCAB: list[tuple[str, list[str]]] = [
    # emissions
    ("scope 1", ["c:scope1"]), ("scope one", ["c:scope1"]), ("direct emission", ["c:scope1"]),
    ("scope 2", ["c:scope2"]), ("scope two", ["c:scope2"]), ("indirect emission", ["c:scope2"]),
    ("emissions intensity", ["c:intensityPerEmployee"]),
    ("emission intensity", ["c:intensityPerEmployee"]),
    ("carbon intensity", ["c:intensityPerEmployee"]), ("ghg intensity", ["c:intensityPerEmployee"]),
    ("intensity per employee", ["c:intensityPerEmployee"]),
    ("emission", _EMISSIONS), ("carbon", _EMISSIONS), ("co2", _EMISSIONS), ("ghg", _EMISSIONS),
    ("greenhouse gas", _EMISSIONS), ("footprint", _EMISSIONS), ("tco2e", _EMISSIONS),
    # energy
    ("renewable share", ["c:renewableShare"]), ("share of renewable", ["c:renewableShare"]),
    ("renewable energy share", ["c:renewableShare"]), ("renewables share", ["c:renewableShare"]),
    ("renewable percentage", ["c:renewableShare"]),
    ("renewable", ["m:renewable_kwh", "c:renewableShare"]),
    ("solar", ["m:renewable_kwh", "c:renewableShare"]),
    ("green energy", ["m:renewable_kwh", "c:renewableShare"]),
    ("grid electricity", ["m:electricity_kwh"]), ("electricity", ["m:electricity_kwh"]),
    ("power consumption", ["m:electricity_kwh"]), ("kwh", ["m:electricity_kwh"]),
    ("energy", _ENERGY), ("diesel", ["m:diesel_litres"]),
    ("petrol", ["m:petrol_litres"]), ("gasoline", ["m:petrol_litres"]),
    ("fuel", ["m:diesel_litres", "m:petrol_litres", "c:scope1"]),
    # water
    ("water withdrawn", ["m:water_kl", "c:waterIntensity"]),
    ("water withdrawal", ["m:water_kl", "c:waterIntensity"]),
    ("withdraw", ["m:water_kl", "c:waterIntensity"]),
    ("withdrew", ["m:water_kl", "c:waterIntensity"]),
    ("water consumption", ["m:water_kl", "c:waterIntensity"]),
    ("water consumed", ["m:water_kl", "c:waterIntensity"]),
    ("water use", ["m:water_kl", "c:waterIntensity"]),
    ("water usage", ["m:water_kl", "c:waterIntensity"]),
    ("water recycled", ["m:water_recycled_kl", "c:waterRecycledShare"]),
    ("recycled water", ["m:water_recycled_kl", "c:waterRecycledShare"]),
    ("water reuse", ["m:water_recycled_kl", "c:waterRecycledShare"]),
    ("reused water", ["m:water_recycled_kl", "c:waterRecycledShare"]),
    ("water recycling", ["m:water_recycled_kl", "c:waterRecycledShare"]),
    ("water intensity", ["c:waterIntensity"]),
    ("water", _WATER),
    # waste
    ("hazardous waste", ["m:hazardous_waste_t"]), ("hazardous", ["m:hazardous_waste_t"]),
    ("waste recycled", ["m:waste_recycled_t", "c:wasteDivertedShare"]),
    ("recycled waste", ["m:waste_recycled_t", "c:wasteDivertedShare"]),
    ("waste diverted", ["m:waste_recycled_t", "c:wasteDivertedShare"]),
    ("diverted", ["m:waste_recycled_t", "c:wasteDivertedShare"]),
    ("diversion", ["m:waste_recycled_t", "c:wasteDivertedShare"]),
    ("recycling rate", ["c:wasteDivertedShare"]),
    ("landfill", ["m:waste_total_t", "c:wasteDivertedShare"]),
    ("total waste", ["m:waste_total_t"]), ("waste generated", ["m:waste_total_t"]),
    ("waste", _WASTE),
    # people
    ("employee count", ["m:employees_total"]), ("number of employees", ["m:employees_total"]),
    ("how many employees", ["m:employees_total"]), ("how many people", ["m:employees_total"]),
    ("headcount", ["m:employees_total"]), ("head count", ["m:employees_total"]),
    ("workforce", ["m:employees_total", "m:employees_female", "c:genderDiversity"]),
    ("employee", ["m:employees_total"]), ("staff", ["m:employees_total"]),
    ("female employee", ["m:employees_female", "c:genderDiversity"]),
    ("women employee", ["m:employees_female", "c:genderDiversity"]),
    ("number of women", ["m:employees_female", "c:genderDiversity"]),
    ("gender diversity", ["c:genderDiversity", "m:employees_female", "m:women_in_management_pct"]),
    ("gender", ["c:genderDiversity", "m:employees_female", "m:women_in_management_pct"]),
    ("diversity", ["c:genderDiversity", "m:women_in_management_pct", "c:boardDiversity"]),
    ("women", ["c:genderDiversity", "m:employees_female", "m:women_in_management_pct"]),
    ("female", ["c:genderDiversity", "m:employees_female", "m:women_in_management_pct"]),
    ("women in management", ["m:women_in_management_pct"]),
    ("female manager", ["m:women_in_management_pct"]),
    ("women manager", ["m:women_in_management_pct"]),
    ("women in leadership", ["m:women_in_management_pct"]),
    ("training per employee", ["c:trainingPerEmployee"]),
    ("training", ["m:training_hours", "c:trainingPerEmployee"]),
    ("upskilling", ["m:training_hours", "c:trainingPerEmployee"]),
    ("ltifr", ["c:ltifr", "m:ltifr", "m:hours_worked"]),
    ("lost time injury frequency", ["c:ltifr", "m:ltifr", "m:hours_worked"]),
    ("injury rate", ["c:ltifr", "m:ltifr"]), ("injury frequency", ["c:ltifr", "m:ltifr"]),
    ("accident rate", ["c:ltifr", "m:ltifr"]),
    ("lost time injurie", ["m:ltifr", "c:ltifr"]), ("injurie", ["m:ltifr", "c:ltifr"]),
    ("injury", ["m:ltifr", "c:ltifr"]), ("accident", ["m:ltifr", "c:ltifr"]),
    ("safety", ["c:ltifr", "m:ltifr", "m:hours_worked"]),
    ("hours worked", ["m:hours_worked"]), ("man hours", ["m:hours_worked"]),
    ("person hours", ["m:hours_worked"]),
    ("attrition", ["m:attrition_pct"]), ("turnover", ["m:attrition_pct"]),
    ("retention", ["m:attrition_pct"]),
    ("csr spend", ["m:csr_spend"]), ("csr", ["m:csr_spend"]), ("community investment", ["m:csr_spend"]),
    ("community spend", ["m:csr_spend"]), ("social investment", ["m:csr_spend"]),
    ("philanthropy", ["m:csr_spend"]), ("donation", ["m:csr_spend"]),
    ("charity", ["m:csr_spend"]), ("community", ["m:csr_spend"]),
    ("complaint", ["m:complaints_consumer"]),
    ("supplier", ["m:supplier_assessed_pct"]), ("supply chain", ["m:supplier_assessed_pct"]),
    # governance
    ("board size", ["m:board_size"]), ("number of director", ["m:board_size"]),
    ("independent director", ["m:board_independent", "c:boardIndependence"]),
    ("board independence", ["c:boardIndependence", "m:board_independent"]),
    ("independence", ["c:boardIndependence", "m:board_independent"]),
    ("women on the board", ["m:board_female", "c:boardDiversity"]),
    ("women on board", ["m:board_female", "c:boardDiversity"]),
    ("female director", ["m:board_female", "c:boardDiversity"]),
    ("board diversity", ["c:boardDiversity", "m:board_female"]),
    ("board gender", ["c:boardDiversity", "m:board_female"]),
    ("director", _BOARD), ("board", _BOARD),
    ("anti corruption", ["m:anti_corruption_policy", "m:corruption_cases"]),
    ("anti bribery", ["m:anti_corruption_policy", "m:corruption_cases"]),
    ("bribery", ["m:anti_corruption_policy", "m:corruption_cases"]),
    ("corruption", ["m:corruption_cases", "m:anti_corruption_policy"]),
    ("whistleblower", ["m:whistleblower_policy"]), ("whistle blower", ["m:whistleblower_policy"]),
    ("whistleblowing", ["m:whistleblower_policy"]), ("speak up", ["m:whistleblower_policy"]),
    ("grievance", ["m:grievance_mechanism"]),
    ("data breach", ["m:data_breaches"]), ("breach", ["m:data_breaches"]),
    ("privacy", ["m:data_breaches"]), ("cyber", ["m:data_breaches"]),
    ("data protection", ["m:data_breaches"]),
    ("esg oversight", ["m:board_esg_oversight"]), ("oversight", ["m:board_esg_oversight"]),
    ("sustainability committee", ["m:board_esg_oversight"]),
    ("esg committee", ["m:board_esg_oversight"]),
    ("policies", _POLICIES), ("policy", _POLICIES),
]
_VOCAB_RX = [
    (re.compile(rf"(?<![a-z0-9]){re.escape(p)}s?(?![a-z0-9])"), p, keys) for p, keys in _VOCAB
]

_CALC_ROWS = {
    "totalCo2": ("Total GHG emissions", "tCO₂e", True, "E"),
    "scope1": ("Scope 1 emissions", "tCO₂e", True, "E"),
    "scope2": ("Scope 2 emissions", "tCO₂e", True, "E"),
    "intensityPerEmployee": ("Emissions intensity", "kgCO₂e/employee", True, "E"),
    "totalEnergy": ("Total energy consumed", "kWh", True, "E"),
    "renewableShare": ("Renewable energy share", "%", False, "E"),
    "waterIntensity": ("Water intensity", "kL/employee", True, "E"),
    "waterRecycledShare": ("Water recycled", "%", False, "E"),
    "wasteDivertedShare": ("Waste diverted from disposal", "%", False, "E"),
    "genderDiversity": ("Gender diversity", "%", False, "S"),
    "trainingPerEmployee": ("Training per employee", "hours", False, "S"),
    "ltifr": ("LTIFR (lost-time injury frequency rate)", "per 1M hours", True, "S"),
    "boardIndependence": ("Board independence", "%", False, "G"),
    "boardDiversity": ("Board gender diversity", "%", False, "G"),
}

# What each calculated metric is built from, so a missing one can say why.
_CALC_INPUTS = {
    "totalCo2": ["electricity_kwh", "diesel_litres", "petrol_litres"],
    "scope1": ["diesel_litres", "petrol_litres"],
    "scope2": ["electricity_kwh"],
    "intensityPerEmployee": ["electricity_kwh", "diesel_litres", "employees_total"],
    "totalEnergy": ["electricity_kwh", "renewable_kwh", "diesel_litres", "petrol_litres"],
    "renewableShare": ["renewable_kwh", "electricity_kwh"],
    "waterIntensity": ["water_kl", "employees_total"],
    "waterRecycledShare": ["water_recycled_kl", "water_kl"],
    "wasteDivertedShare": ["waste_recycled_t", "waste_total_t"],
    "genderDiversity": ["employees_female", "employees_total"],
    "trainingPerEmployee": ["training_hours", "employees_total"],
    "ltifr": ["ltifr", "hours_worked"],
    "boardIndependence": ["board_independent", "board_size"],
    "boardDiversity": ["board_female", "board_size"],
}

_CALC_FORMULA = {
    "totalCo2": "Scope 1 + Scope 2 (location-based)",
    "scope1": "diesel × 2.68 + petrol × 2.31 kgCO₂e per litre",
    "scope2": "grid electricity × 0.727 kgCO₂e/kWh (India CEA factor)",
    "intensityPerEmployee": "total emissions ÷ employees",
    "totalEnergy": "grid + renewable electricity + fuel energy",
    "renewableShare": "renewable electricity ÷ total energy",
    "waterIntensity": "water withdrawn ÷ employees",
    "waterRecycledShare": "water recycled ÷ water withdrawn",
    "wasteDivertedShare": "waste diverted ÷ total waste",
    "genderDiversity": "female employees ÷ total employees",
    "trainingPerEmployee": "training hours ÷ employees",
    "ltifr": "lost-time injuries × 1,000,000 ÷ hours worked",
    "boardIndependence": "independent directors ÷ board size",
    "boardDiversity": "women on the board ÷ board size",
}


def metric_keys_in(q: str) -> list[str]:
    """Metric references in a question: longest phrases win, in reading order."""
    hits = []
    for rx, phrase, keys in _VOCAB_RX:
        for m in rx.finditer(q):
            hits.append((m.start(), m.end(), keys))
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    taken: list[tuple[int, int, list[str]]] = []
    for s, e, keys in hits:
        if all(e <= ts or s >= te for ts, te, _ in taken):
            taken.append((s, e, keys))
    taken.sort()
    # "how much water did we withdraw": "withdraw" is specific, "water" is the
    # whole water group. Keep the specific one only.
    sets = [set(k) for _, _, k in taken]
    taken = [
        t for i, t in enumerate(taken)
        if not any(j != i and sets[j] < sets[i] for j in range(len(sets)))
    ]
    out: list[str] = []
    for _, _, keys in taken:
        for k in keys:
            if k not in out:
                out.append(k)
    return out[:10]


def _metric_line(subject: Subject, ref: str, calc: dict[str, dict]) -> tuple[str, str | None]:
    """One bullet for a metric reference, and the key to cite if it has a value."""
    kind, key = ref.split(":", 1)
    year = subject.year
    if kind == "c":
        label, unit, lower, _ = _CALC_ROWS[key]
        row = calc.get(key)
        if row:
            basis = row.get("basis") or _CALC_FORMULA[key]
            text = (
                f"• **{label}: {_fmt(row['value'], unit)}**"
                f"{_change_text(row['value'], row.get('previous'), lower)} ({basis})"
            )
            return text, key
        missing = [
            METRICS_BY_KEY[k]["label"].lower()
            for k in _CALC_INPUTS[key]
            if not _is_num(subject.values.get(k))
        ]
        need = f" — needs {', '.join(missing)}" if missing else ""
        return f"• {label}: can't be calculated for FY {year}{need}", None

    m = METRICS_BY_KEY[key]
    v = subject.values.get(key)
    maps = ", ".join(m["mapsTo"])
    if not _is_num(v):
        return f"• {m['label']}: **not entered** for FY {year} (feeds {maps})", None
    prev = (subject.previous or {}).get(key)
    lower = True if key in ("hazardous_waste_t", "corruption_cases", "data_breaches",
                            "complaints_consumer", "attrition_pct", "ltifr") else None
    change = "" if m["unit"] == "yes/no" else _change_text(v, prev if _is_num(prev) else None, lower)
    unit = m["unit"]
    if unit == "currency":
        cur = subject.company.currency or ""
        shown = f"{format_value(v, '')} {cur}".strip()
    else:
        shown = _fmt(v, unit)
    return f"• **{m['label']}: {shown}**{change} ({maps})", key


# ---------------------------------------------------------------------------
# Companies named in a question
# ---------------------------------------------------------------------------

_SUFFIX = re.compile(
    r"(,?\s+(inc|corp|co|ltd|plc|llc|lp|sa|nv|ag|se|group|holdings?|company|corporation|"
    r"incorporated|limited|international|intl|cos|trust|bancorp)\.?)+$",
    re.I,
)

# Company names in the dataset that are also ordinary words. They only
# count when written as a proper noun ("Target's score", "ask Visa").
_COMMON = {
    "advanced", "advent", "affirm", "align", "alliant", "american", "ammo", "apple",
    "booking", "boston", "carnival", "catalyst", "citizens", "constellation", "corning",
    "devon", "dominion", "dover", "duke", "eaton", "edison", "enact", "fox", "franklin",
    "gap", "gulf", "hawaiian", "haynes", "holly", "home", "horizon", "match", "mosaic",
    "news", "northern", "pinnacle", "plexus", "pool", "porch", "powered", "principal",
    "progressive", "regions", "southern", "target", "triton", "us", "visa", "waters", "x",
    "zebra", "lumen", "copart", "trane", "yeti", "seagate", "oracle", "masco", "nucor",
    "dow", "cna", "aes", "agm", "cf", "hp", "vf", "pra", "ptc", "f5", "aon", "cme",
}
# Multi-word names that are also ESG phrases.
_GENERIC_PHRASES = {
    "waste management", "us energy", "public storage", "realty income", "power integrations",
    "matrix service", "clear secure", "health catalyst", "polar power", "global payments",
    "advanced emissions solutions", "global water resources", "sustainable infrastructure",
}
_ALIASES = {
    "google": "Alphabet", "facebook": "Meta Platforms", "meta": "Meta Platforms",
    "amazon": "Amazon.com", "coke": "Coca-Cola", "coca cola": "Coca-Cola",
    "pepsi": "PepsiCo", "disney": "Walt Disney", "exxon": "Exxon Mobil",
    "exxonmobil": "Exxon Mobil", "jpmorgan": "JPMorgan Chase", "jp morgan": "JPMorgan Chase",
    "goldman": "Goldman Sachs", "j and j": "Johnson & Johnson", "p and g": "Procter & Gamble",
    "mcdonalds": "McDonald's", "lowes": "Lowe's", "walgreens": "Walgreens Boots Alliance",
    "costco": "Costco Wholesale", "lockheed": "Lockheed Martin", "northrop": "Northrop Grumman",
    "chipotle": "Chipotle Mexican Grill", "citi": "Citigroup", "bofa": "Bank of America",
    "ge": "General Electric", "gm": "General Motors", "ford": "Ford Motor",
    "intel": "Intel", "ibm": "International Business Machines",
}
# Upper-case words that are ESG vocabulary, not tickers.
_NOT_TICKERS = {
    "ESG", "CSR", "GHG", "BRSR", "CSRD", "ESRS", "LTIFR", "CO2", "KPI", "KPIS", "CEO", "CFO",
    "EU", "UK", "USA", "AI", "FY", "NGRBC", "SEBI", "GRI", "TCFD", "ISSB", "SBTI", "CDP",
    "SASB", "UN", "SDG", "SDGS", "PDF", "HR", "IT", "OK", "NA", "ID", "IFRS", "EFRAG", "CEA",
    "DEI", "EV", "EVS", "LPG", "KL", "KWH", "MWH", "GJ", "API", "I", "A", "AN", "ON", "IN",
    "OF", "VS", "AND", "OR", "THE", "WHAT", "HOW", "WHO", "WHY", "IS", "ARE", "OUR", "WE",
}


def _core(name: str) -> str:
    c = re.sub(r"^the\s+", "", name.strip(), flags=re.I)
    c = _SUFFIX.sub("", c).strip().rstrip("&").strip()
    return c or name


class Universe:
    """Every company with its rating, loaded once per question."""

    def __init__(self, db: Session):
        self.companies: list[Company] = list(
            db.scalars(select(Company).options(selectinload(Company.rating))).all()
        )
        self.by_ticker = {(c.ticker or "").upper(): c for c in self.companies if c.ticker}
        self.cores = [(_core(c.name), c) for c in self.companies]
        industries: dict[str, list[Company]] = {}
        display: dict[str, str] = {}
        for c in self.companies:
            key = industry_key(c.industry)
            if not key:
                continue
            industries.setdefault(key, []).append(c)
            display.setdefault(key, (c.industry or "").strip())
        self.industries = industries
        self.industry_display = display
        self.rated_industries = {
            k for k, cs in industries.items() if sum(1 for c in cs if c.rating) >= 2
        }

    # -- name matching ----------------------------------------------------

    def find_named(self, question: str) -> list[Company]:
        """Companies the question names, in the order they appear."""
        found: list[tuple[int, Company]] = []
        lowered = question.lower().replace("’", "'")

        def add(pos: int, c: Company | None):
            if c and all(c.id != x.id for _, x in found):
                found.append((pos, c))

        for m in re.finditer(r"\b[A-Z][A-Z0-9.&-]{0,5}\b", question):
            tok = m.group(0).rstrip(".")
            if tok in _NOT_TICKERS or len(tok) < 2:
                continue
            add(m.start(), self.by_ticker.get(tok))

        for alias, target in _ALIASES.items():
            m = re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?:'s)?(?![a-z0-9])", _norm(question).strip())
            if m:
                hit = next((c for core, c in self.cores if core.lower() == target.lower()), None)
                hit = hit or next(
                    (c for c in self.companies if c.name.lower().startswith(target.lower())), None
                )
                if hit:
                    pos = lowered.find(alias.split()[0])
                    add(pos if pos >= 0 else 0, hit)

        for core, c in sorted(self.cores, key=lambda x: -len(x[0])):
            if len(core) < 2:
                continue
            pattern = rf"(?<![A-Za-z0-9]){re.escape(core)}(?:'s|s'|')?(?![A-Za-z0-9])"
            exact = re.search(pattern, question)
            loose = re.search(pattern, question, flags=re.I)
            if not loose:
                continue
            low = core.lower()
            single = " " not in core
            if single and (low in _COMMON or len(core) <= 3):
                # Only as a proper noun, and not merely the first word of a sentence
                # unless it's possessive ("Target's score").
                if not exact:
                    continue
                at_start = exact.start() == 0 or question[: exact.start()].rstrip().endswith(
                    (".", "?", "!")
                )
                if at_start and not exact.group(0).endswith(("'s", "'")):
                    continue
                if len(core) <= 3 and not core.isupper():
                    continue
            elif not single and low in _GENERIC_PHRASES and not exact:
                continue
            add(loose.start(), c)

        found.sort(key=lambda x: x[0])
        # Drop a match that sits inside a longer one ("Boston" in "Boston Scientific").
        names = [c for _, c in found]
        out = []
        for c in names:
            core = _core(c.name).lower()
            if any(core != _core(o.name).lower() and core in _core(o.name).lower() for o in names):
                continue
            out.append(c)
        return out[:3]

    # -- industries -------------------------------------------------------

    def industry_in(self, q: str) -> str | None:
        best: tuple[int, str] | None = None
        for key in self.rated_industries:
            for phrase in _industry_phrases(key):
                if re.search(rf"(?<![a-z]){re.escape(phrase)}s?(?![a-z])", q):
                    if best is None or len(phrase) > best[0]:
                        best = (len(phrase), key)
        return best[1] if best else None

    def peer_industry(self, company: Company) -> str | None:
        """The dataset industry a company belongs to, matching loose spellings."""
        key = industry_key(company.industry)
        if not key:
            return None
        rated = [c for c in self.industries.get(key, []) if c.rating and c.id != company.id]
        if rated:
            return key
        return self.industry_in(f" {key} ") or key

    def peers(self, company: Company) -> list[Company]:
        key = self.peer_industry(company)
        group = list(self.industries.get(key, [])) if key else []
        if group and all(c.id != company.id for c in group):
            group.append(company)
        return group


def industry_key(industry: str | None) -> str:
    s = (industry or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z ]", " ", s)
    s = " ".join(s.split())
    return "" if s in ("", "n a", "na", "none") else s


_INDUSTRY_ALIASES = {
    "automobiles": ["auto", "automotive", "car maker", "carmaker", "car", "ev", "vehicle"],
    "technology": ["tech", "software", "it"],
    "banking": ["bank"],
    "pharmaceuticals": ["pharma", "drug"],
    "biotechnology": ["biotech"],
    "energy": ["oil and gas", "oil", "gas"],
    "semiconductors": ["chip", "chipmaker", "semiconductor"],
    "utilities": ["utility", "power company", "power companies"],
    "airlines": ["airline", "aviation"],
    "insurance": ["insurer"],
    "real estate": ["property", "reit"],
    "hotels restaurants and leisure": ["hotel", "restaurant", "leisure", "hospitality"],
    "metals and mining": ["mining", "miner", "metal", "steel"],
    "textiles apparel and luxury goods": ["textile", "apparel", "fashion", "luxury"],
    "food products": ["food"],
    "beverages": ["beverage", "drinks"],
    "telecommunication": ["telecom", "telco"],
    "media": ["entertainment"],
    "health care": ["healthcare", "hospital"],
    "aerospace and defense": ["aerospace", "defense", "defence"],
    "logistics and transportation": ["logistics", "shipping", "transport"],
}


def _industry_phrases(key: str) -> list[str]:
    singular = " ".join(w[:-1] if w.endswith("s") and len(w) > 4 else w for w in key.split())
    return [key, singular, *_INDUSTRY_ALIASES.get(key, [])]


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------

_GLOSSARY: list[tuple[tuple[str, ...], str, str]] = [
    (("scope 3", "scope three", "value chain emission"), "Scope 3",
     "Scope 3 covers every other indirect emission in the value chain — purchased goods, "
     "transport, business travel, employee commuting, use and disposal of sold products. The "
     "GHG Protocol splits it into 15 categories, and for most companies it is the largest "
     "share of the footprint.\n\n**This platform does not calculate Scope 3**: it needs "
     "spend or activity data by supplier and category that no metric here collects. ESRS E1 "
     "asks for Scope 3 where material; in BRSR it is a leadership (voluntary) indicator."),
    (("scope 1", "scope one"), "Scope 1",
     "Scope 1 is direct emissions from sources the company owns or controls — fuel burned in "
     "boilers, generators and company vehicles, plus process and fugitive emissions. Here it is "
     "calculated from diesel (2.68 kgCO₂e/L) and petrol (2.31 kgCO₂e/L)."),
    (("scope 2", "scope two"), "Scope 2",
     "Scope 2 is indirect emissions from purchased electricity, heat or steam. Here it is grid "
     "electricity × the India CEA grid factor (0.727 kgCO₂e/kWh, FY 2023-24 database), the "
     "location-based method."),
    (("location based", "market based"), "Location-based vs market-based Scope 2",
     "The GHG Protocol Scope 2 Guidance asks for two figures. **Location-based** uses the "
     "average emission factor of the grid where the power is used. **Market-based** uses the "
     "factors of the electricity actually contracted — green tariffs, PPAs, certificates. This "
     "platform reports location-based only."),
    (("ghg protocol",), "GHG Protocol",
     "The GHG Protocol is the standard almost every framework uses for carbon accounting. It "
     "defines Scope 1, 2 and 3, the organisational boundary rules and the Scope 2 dual-reporting "
     "method."),
    (("ltifr", "lost time injury frequency"), "LTIFR",
     "LTIFR (lost-time injury frequency rate) = lost-time injuries × 1,000,000 ÷ hours worked: "
     "injuries serious enough to cost at least a shift, per million hours. Lower is better. BRSR "
     "Principle 3 asks for it per one million person-hours."),
    (("brsr core",), "BRSR Core",
     "BRSR Core is a subset of BRSR key performance indicators, grouped under nine ESG "
     "attributes, that SEBI requires to be assured or assessed by a third party. It was "
     "introduced in 2023 with a phased start by market capitalisation. SEBI has revised the "
     "glide path since, so check the latest circular for the year you report.\n\nThe nine "
     "attributes: " + "; ".join(BRSR_CORE_ATTRIBUTES) + "."),
    (("brsr", "business responsibility and sustainability"), "BRSR",
     "The Business Responsibility and Sustainability Report is SEBI's mandatory ESG disclosure "
     "for India's top 1,000 listed companies by market capitalisation, required from FY 2022-23. "
     "It has three sections: A general disclosures, B management and process, C principle-wise "
     "performance against the nine NGRBC principles, each with essential (mandatory) and "
     "leadership (voluntary) indicators."),
    (("ngrbc", "national guidelines on responsible business"), "NGRBC principles",
     "The National Guidelines on Responsible Business Conduct are the nine principles BRSR "
     "Section C is organised by."),
    (("double materiality",), "Double materiality",
     "Double materiality is the CSRD test for what to report: a topic is material if the company "
     "has a significant **impact** on people or the environment (impact materiality), or if it "
     "creates significant **financial** risk or opportunity for the company (financial "
     "materiality) — either is enough. This platform does not run that assessment for you."),
    (("materiality",), "Materiality",
     "Materiality decides which topics a report has to cover. ISSB standards use financial "
     "materiality; GRI uses impact materiality; CSRD requires both (double materiality)."),
    (("csrd", "corporate sustainability reporting directive"), "CSRD",
     "The Corporate Sustainability Reporting Directive is the EU law that requires in-scope "
     "companies to report under the European Sustainability Reporting Standards (ESRS), with "
     "limited assurance. The first companies reported for FY 2024. In 2025 the EU's Omnibus "
     "package postponed the later waves and moved to cut the scope to far larger companies, so "
     "check the current text before relying on any date or threshold."),
    (("esrs", "european sustainability reporting standard"), "ESRS",
     "The European Sustainability Reporting Standards are the disclosure standards under CSRD. "
     "The first set has 12: ESRS 1 and 2 (cross-cutting), E1–E5 environment, S1–S4 social and "
     "G1 business conduct. ESRS 2 always applies; the topical ones depend on the double "
     "materiality assessment. A simplified revision was being prepared in 2025-26."),
    (("issb", "ifrs s1", "ifrs s2"), "ISSB",
     "The International Sustainability Standards Board issues IFRS S1 (general requirements) "
     "and IFRS S2 (climate). They focus on financial materiality — what matters to investors — "
     "and built on the TCFD recommendations."),
    (("tcfd",), "TCFD",
     "The Task Force on Climate-related Financial Disclosures set out climate reporting under "
     "four pillars: governance, strategy, risk management, metrics and targets. It disbanded in "
     "2023 once the ISSB's IFRS S2 absorbed its recommendations."),
    (("gri",), "GRI",
     "The Global Reporting Initiative standards are the most widely used voluntary sustainability "
     "reporting standards, built around a company's impacts on the economy, environment and "
     "people."),
    (("sbti", "science based target"), "Science-based targets",
     "A science-based target is an emissions-reduction target consistent with limiting warming "
     "to 1.5°C. The Science Based Targets initiative (SBTi) validates them."),
    (("net zero", "net zero"), "Net zero",
     "Net zero means cutting emissions across Scopes 1, 2 and 3 as far as possible — typically "
     "by 90% or more — and neutralising only the residual with permanent removals. Offsets "
     "bought instead of reductions do not count under the SBTi Net-Zero Standard."),
    (("carbon offset", "offset", "carbon credit"), "Carbon offsets",
     "A carbon credit represents a tonne of CO₂e avoided or removed elsewhere. Frameworks ask "
     "for them to be reported separately from gross emissions; they do not reduce Scope 1, 2 or "
     "3."),
    (("emission factor",), "Emission factor",
     "An emission factor converts activity data into emissions, e.g. kgCO₂e per kWh or per "
     "litre. Ask \"what emission factors do you use\" to see the ones this platform applies."),
    (("esg rating", "esg grade", "rating grade"), "ESG ratings in this app",
     "The ratings shown for the ~700 listed companies come from a third-party ESG ratings "
     "dataset imported with the company list: a score and letter grade (e.g. BBB, BB, A) per "
     "pillar and overall, with a High/Medium/Low level. The percentile is this app's own: where "
     "the score ranks among all imported companies. The ratings are not BRSR or CSRD "
     "disclosures, and the app does not recompute them."),
    (("percentile",), "Percentile",
     "The percentile shows where a rating score sits among all imported companies: 80 means the "
     "score is higher than about 80% of them."),
    (("readiness score", "readiness"), "Readiness score",
     "The readiness score (0–100 per pillar) is this platform's own heuristic: 40% how complete "
     "the pillar's data is, 60% performance on a few indicators (renewable share, waste "
     "diverted, water recycled; gender diversity, training, LTIFR; policies, board independence "
     "and diversity). It is not a rating from any agency or a framework requirement."),
    (("esg",), "ESG",
     "ESG stands for environmental, social and governance: the three groups of non-financial "
     "factors — emissions, energy, water, waste; workforce, safety, community; board, ethics, "
     "policies — that investors, regulators and customers use to judge how a company is run "
     "and the risks it carries."),
]

_DEFINE_RX = re.compile(
    r" (what is|what's|whats|what are|what does|define|definition|meaning|mean|explain|"
    r"tell me about|difference between|how is .* calculated|what do you mean) "
)


def glossary_hits(q: str) -> list[tuple[str, str]]:
    """Terms named in the question, most specific first, without overlap."""
    out: list[tuple[str, str]] = []
    spans: list[tuple[int, int]] = []
    for terms, title, text in _GLOSSARY:
        for t in terms:
            m = re.search(rf"(?<![a-z0-9]){re.escape(t)}s?(?![a-z0-9])", q)
            if m and all(m.end() <= s or m.start() >= e for s, e in spans):
                spans.append((m.start(), m.end()))
                out.append((title, text))
                break
    return out


# ---------------------------------------------------------------------------
# Answer sections
# ---------------------------------------------------------------------------


@dataclass
class Reply:
    parts: list[str] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)

    def add(self, text: str, cites: list[str] | None = None):
        if text and text not in self.parts:
            self.parts.append(text)
        for c in cites or []:
            if c not in self.citations:
                self.citations.append(c)


def _no_data_line(s: Subject) -> str:
    return (
        f"No ESG figures have been saved for {s.name} yet. Choose the company, then use "
        "**Data entry** or **Upload report** to add them — every calculation, the dashboard and "
        "the report build from those figures."
    )


def section_metrics(s: Subject, refs: list[str]) -> tuple[str, list[str]]:
    calc = s.calc()
    lines, cites = [], []
    for ref in refs:
        line, key = _metric_line(s, ref, calc)
        lines.append(line)
        if key:
            cites.append(key)
    head = f"**{s.name} — FY {s.year}**" if s.year else f"**{s.name}**"
    body = "\n".join(lines)
    if not s.has_data:
        r = rating_dict(s.company)
        extra = ""
        if r.get("total", {}).get("grade"):
            extra = (
                "\n\nWhat the app does hold is its imported ESG rating: "
                f"environmental **{r['environment']['grade']}**, social **{r['social']['grade']}**, "
                f"governance **{r['governance']['grade']}**, overall **{r['total']['grade']}**."
            )
        return f"{head}\n{_no_data_line(s)}{extra}", []
    if not cites:
        body += (
            "\n\nNone of these has been entered yet. Add them on **Data entry** (or upload a "
            "report) and ask again."
        )
    return f"{head}\n{body}", cites


def section_rating(s: Subject, uni: Universe, pillar: str | None) -> str:
    r = rating_dict(s.company)
    if not r or not r.get("total", {}).get("grade"):
        return (
            f"{s.name} has no imported ESG rating — it isn't one of the listed companies in the "
            "ratings dataset. Its readiness score comes from the figures you enter instead."
        )
    pillars = [pillar, "total"] if pillar else ["environment", "social", "governance", "total"]
    peers = uni.peers(s.company)
    lines = []
    for p in pillars:
        d = r.get(p) or {}
        if d.get("grade") is None:
            continue
        bits = []
        if d.get("score") is not None:
            bits.append(f"score {d['score']:g}")
        if d.get("level"):
            bits.append(f"{d['level'].lower()} level")
        if d.get("percentile") is not None:
            bits.append(_pct_text(d["percentile"], uni))
        rank = _industry_rank(s.company, peers, p)
        if rank:
            bits.append(rank)
        lines.append(f"• {PILLARS[p][0]}: **{d['grade']}** ({', '.join(bits)})")
    asof = r.get("as_of")
    return (
        f"**{s.name}** — imported ESG rating{f' (as of {asof})' if asof else ''}\n"
        + "\n".join(lines)
        + "\n\nThese grades come from the third-party ratings dataset, not from BRSR or CSRD "
        "figures, and the app does not recompute them."
    )


def _pct_text(pct: float, uni: "Universe") -> str:
    rated = sum(1 for c in uni.companies if c.rating and c.rating.total_score is not None)
    if pct < 1:
        return f"bottom 1% of {rated} rated companies"
    return f"{_ordinal(pct)} percentile of {rated} rated companies"


def _ordinal(n: float) -> str:
    n = int(round(n))
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _score(c: Company, pillar: str) -> float | None:
    return getattr(c.rating, f"{pillar}_score", None) if c.rating else None


def _industry_rank(c: Company, peers: list[Company], pillar: str) -> str | None:
    scored = [p for p in peers if _score(p, pillar) is not None]
    if len(scored) < 2 or _score(c, pillar) is None:
        return None
    scored.sort(key=lambda p: -_score(p, pillar))
    pos = next(i for i, p in enumerate(scored, 1) if p.id == c.id)
    return f"#{pos} of {len(scored)} in its industry"


def section_readiness(s: Subject) -> tuple[str, list[str]]:
    if not s.has_data:
        return _no_data_line(s), []
    scores = score_pillars(s.values, s.previous)
    overall = overall_score(scores)
    lines = []
    for row in scores:
        prev = row.get("previous")
        delta = f" (was {prev})" if prev is not None and prev != row["value"] else ""
        lines.append(f"• {row['label']}: **{row['value']}/100**{delta}")
    return (
        f"**Readiness score for {s.name}, FY {s.year}: {overall}/100**\n"
        + "\n".join(lines)
        + "\n\nThis is the platform's own heuristic — 40% data completeness, 60% performance on a "
        "few indicators per pillar. It is not an agency rating.",
        [],
    )


def section_gaps(s: Subject) -> tuple[str, list[str]]:
    if not s.has_data:
        return _no_data_line(s), []
    gaps = find_gaps(s.values)
    if not gaps:
        return f"Nothing is missing for FY {s.year} — all {len(METRICS)} metrics have a value.", []
    high = [g for g in gaps if g["severity"] == "high"]
    ordered = sorted(gaps, key=lambda g: {"high": 0, "medium": 1, "low": 2}[g["severity"]])
    listed = "\n".join(
        f"• **{g['label']}** ({g['severity']}) — feeds {', '.join(g['blocks'])}" for g in ordered[:8]
    )
    more = f"\n…and {len(gaps) - 8} more; the Compliance page lists them all." if len(gaps) > 8 else ""
    return (
        f"**{len(gaps)} of {len(METRICS)} metrics are missing** for {s.name}, FY {s.year} "
        f"({len(high)} high priority):\n{listed}{more}",
        [g["metricKey"] for g in ordered[:8]],
    )


def section_framework(s: Subject, fw: str) -> str:
    if fw == "BRSR":
        intro = (
            "**BRSR** (SEBI's Business Responsibility and Sustainability Report) is mandatory for "
            "India's top 1,000 listed companies by market capitalisation. Section A covers general "
            "disclosures, B management and process, and C performance against the nine NGRBC "
            "principles: "
            + "; ".join(f"{p['code']} {p['short']}" for p in NGRBC_PRINCIPLES)
            + "."
        )
    else:
        intro = (
            "**CSRD** requires reporting under the ESRS — "
            + ", ".join(e["code"] for e in ESRS_STANDARDS)
            + ". ESRS 2 always applies; the topical standards apply when the double materiality "
            "assessment finds them material. The EU's 2025 Omnibus package postponed later "
            "waves and moved to narrow the scope — check the current text for your dates."
        )
    if not s.has_data:
        return f"{intro}\n\n{_no_data_line(s)}"
    summ = compliance.summarise(compliance.evaluate(s.values, fw), fw)
    if fw == "BRSR":
        status = (
            f"For {s.name}, FY {s.year}: **{summ['coverage']}% coverage** of the "
            f"{summ['mandatoryTracked']} mandatory BRSR disclosures this platform tracks with a "
            f"metric — {summ['complete']} complete, {summ['partial']} partial, {summ['missing']} "
            f"not started (voluntary indicators included). BRSR has {summ['mandatoryTotal']} "
            f"mandatory disclosures in all, so {summ['mandatoryTotal'] - summ['mandatoryTracked']} "
            "need writing up as narrative regardless."
        )
    else:
        status = (
            f"For {s.name}, FY {s.year}: **{summ['coverage']}% coverage** of the ESRS datapoints "
            f"tracked here; {summ['narrative']} standards have no numeric metric mapped and are "
            "narrative only."
        )
    return f"{intro}\n\n{status}"


def section_brsr_core(s: Subject) -> str:
    return (
        "BRSR Core groups key indicators under nine attributes: "
        + "; ".join(BRSR_CORE_ATTRIBUTES)
        + ". SEBI requires them to be assured or assessed by a third party, phased in by market "
        "capitalisation; check the latest circular for which year applies to you."
    )


_RECS = [
    # (test, text, keys) — evaluated over values and calculated metrics
    (lambda v, c: c.get("renewableShare") is not None and c["renewableShare"] < 30,
     lambda v, c: f"**Raise renewable electricity** — only {c['renewableShare']:.1f}% of energy is "
     "renewable. On-site solar or a green tariff/PPA cuts Scope 2 directly.",
     ["renewableShare", "scope2"]),
    (lambda v, c: c.get("boardIndependence") is not None and c["boardIndependence"] < 50,
     lambda v, c: f"**Strengthen board independence** — {c['boardIndependence']:.1f}% independent; "
     "listed companies in India generally need at least a third, and half where the chair is "
     "an executive.",
     ["boardIndependence"]),
    (lambda v, c: c.get("ltifr") is not None and c["ltifr"] > 1,
     lambda v, c: f"**Cut lost-time injuries** — LTIFR is {c['ltifr']:.2f} per million hours. Root-"
     "cause every lost-time incident and set a reduction target.",
     ["ltifr"]),
    (lambda v, c: c.get("wasteDivertedShare") is not None and c["wasteDivertedShare"] < 50,
     lambda v, c: f"**Divert more waste from disposal** — {c['wasteDivertedShare']:.1f}% is "
     "recycled or recovered. Segregation at source and recycler contracts move this fastest.",
     ["wasteDivertedShare"]),
    (lambda v, c: c.get("waterRecycledShare") is not None and c["waterRecycledShare"] < 20,
     lambda v, c: f"**Recycle more water** — {c['waterRecycledShare']:.1f}% of withdrawal is "
     "reused. Treated-water reuse also helps BRSR Principle 6 leadership indicators.",
     ["waterRecycledShare"]),
    (lambda v, c: c.get("genderDiversity") is not None and c["genderDiversity"] < 30,
     lambda v, c: f"**Improve gender diversity** — women are {c['genderDiversity']:.1f}% of the "
     "workforce. Set hiring and promotion targets and report them.",
     ["genderDiversity"]),
    (lambda v, c: c.get("boardDiversity") is not None and c["boardDiversity"] < 30,
     lambda v, c: f"**Add women to the board** — {c['boardDiversity']:.1f}% of directors are "
     "women.",
     ["boardDiversity"]),
    (lambda v, c: c.get("trainingPerEmployee") is not None and c["trainingPerEmployee"] < 12,
     lambda v, c: f"**Invest in training** — {c['trainingPerEmployee']:.1f} hours per employee a "
     "year.",
     ["trainingPerEmployee"]),
    (lambda v, c: _is_num(v.get("attrition_pct")) and v["attrition_pct"] > 20,
     lambda v, c: f"**Address attrition** — {v['attrition_pct']:g}% voluntary attrition.",
     ["attrition_pct"]),
    (lambda v, c: _is_num(v.get("supplier_assessed_pct")) and v["supplier_assessed_pct"] < 50,
     lambda v, c: f"**Assess more suppliers** — {v['supplier_assessed_pct']:g}% have been "
     "screened on social criteria.",
     ["supplier_assessed_pct"]),
    (lambda v, c: _is_num(v.get("corruption_cases")) and v["corruption_cases"] > 0,
     lambda v, c: f"**Close out corruption cases** — {v['corruption_cases']:g} confirmed. Disclose "
     "the actions taken; BRSR Principle 1 asks for them.",
     ["corruption_cases"]),
    (lambda v, c: _is_num(v.get("data_breaches")) and v["data_breaches"] > 0,
     lambda v, c: f"**Fix data-privacy controls** — {v['data_breaches']:g} "
     f"breach{'' if v['data_breaches'] == 1 else 'es'} reported.",
     ["data_breaches"]),
]


def section_recommendations(s: Subject) -> tuple[str, list[str]]:
    if not s.has_data:
        return _no_data_line(s), []
    v = s.values
    c = {k: r["value"] for k, r in s.calc().items()}
    recs, cites = [], []
    for name, label in (
        ("anti_corruption_policy", "an anti-corruption policy"),
        ("whistleblower_policy", "a whistleblower mechanism"),
        ("grievance_mechanism", "a stakeholder grievance mechanism"),
        ("board_esg_oversight", "board-level ESG oversight"),
    ):
        if v.get(name) == 0:
            recs.append(f"**Put {label} in place** — it is recorded as absent, and BRSR asks for it.")
            cites.append(name)
    for test, text, keys in _RECS:
        try:
            if test(v, c):
                recs.append(text(v, c))
                cites.extend(keys)
        except (TypeError, KeyError):
            continue
    gaps = [g for g in find_gaps(v) if g["severity"] == "high"]
    if gaps:
        recs.append(
            "**Fill the high-priority data gaps** — "
            + ", ".join(g["label"].lower() for g in gaps[:5])
            + ". Missing figures block disclosures and pull the readiness score down."
        )
    if not recs:
        return (
            f"Nothing stands out as weak for {s.name} in FY {s.year}: every tracked indicator is "
            "at or above the thresholds this assistant checks. Next steps are Scope 3, a "
            "market-based Scope 2 figure and third-party assurance (BRSR Core).",
            [],
        )
    body = "\n".join(f"{i}. {r}" for i, r in enumerate(recs[:6], 1))
    return f"**Priorities for {s.name}, from FY {s.year} data:**\n{body}", cites


def section_trend(s: Subject) -> tuple[str, list[str]]:
    if not s.has_data:
        return _no_data_line(s), []
    if not s.previous:
        years = ", ".join(str(y) for y in s.years) or "none"
        return (
            f"Only one year of data can be compared for {s.name}: there is no FY {s.year - 1} "
            f"dataset to set against FY {s.year} (years saved: {years}). Enter the prior year on "
            "Data entry to see trends.",
            [],
        )
    moves = []
    for key, row in s.calc().items():
        d = _change(row["value"], row.get("previous"))
        if d is None or abs(d) < 0.5:
            continue
        label, unit, lower, _ = _CALC_ROWS[key]
        good = (d < 0) if lower else (d > 0)
        moves.append((abs(d), good, key,
                      f"• {label}: {_fmt(row['previous'], unit)} → **{_fmt(row['value'], unit)}** "
                      f"({'+' if d > 0 else '−'}{abs(d):.1f}%, {'better' if good else 'worse'})"))
    if not moves:
        return f"Nothing calculated moved by more than 0.5% between FY {s.year - 1} and FY {s.year}.", []
    moves.sort(key=lambda m: -m[0])
    better = sum(1 for m in moves if m[1])
    return (
        f"**FY {s.year - 1} → FY {s.year} for {s.name}:** {better} improved, "
        f"{len(moves) - better} worsened.\n" + "\n".join(m[3] for m in moves[:8]),
        [m[2] for m in moves[:8]],
    )


def section_overview(s: Subject, uni: Universe) -> tuple[str, list[str]]:
    c = s.company
    profile = ", ".join(
        x for x in (
            (c.industry or "").strip() or None,
            f"ticker {c.ticker.upper()}" if c.ticker else None,
            c.country,
            f"{c.employees:,} employees" if c.employees else None,
        ) if x
    )
    parts = [f"**{c.name}**" + (f" — {profile}" if profile else "")]
    r = rating_dict(c)
    if r.get("total", {}).get("grade"):
        t = r["total"]
        pct = f", {_pct_text(t['percentile'], uni)}" if t.get("percentile") is not None else ""
        rank = _industry_rank(c, uni.peers(c), "total")
        parts.append(
            f"Imported ESG rating: **{t['grade']}** overall (E {r['environment']['grade']}, "
            f"S {r['social']['grade']}, G {r['governance']['grade']}{pct}"
            f"{', ' + rank if rank else ''})."
        )
    cites: list[str] = []
    if not s.has_data:
        parts.append(_no_data_line(s))
    else:
        calc = s.calc()
        entered = sum(1 for m in METRICS if _is_num(s.values.get(m["key"])))
        lines = []
        for key in ("totalCo2", "renewableShare", "waterRecycledShare", "wasteDivertedShare",
                    "genderDiversity", "ltifr", "boardIndependence"):
            if key in calc:
                label, unit, lower, _ = _CALC_ROWS[key]
                lines.append(
                    f"• {label}: **{_fmt(calc[key]['value'], unit)}**"
                    f"{_change_text(calc[key]['value'], calc[key].get('previous'), lower)}"
                )
                cites.append(key)
        readiness = overall_score(score_pillars(s.values, s.previous))
        brsr = compliance.summarise(compliance.evaluate(s.values, "BRSR"), "BRSR")
        parts.append(
            f"FY {s.year}: {entered} of {len(METRICS)} metrics entered · readiness "
            f"**{readiness}/100** · BRSR metric coverage **{brsr['coverage']}%**"
        )
        if lines:
            parts.append("\n".join(lines))
        gaps = [g for g in find_gaps(s.values) if g["severity"] == "high"]
        if gaps:
            parts.append("Still missing (high priority): " + ", ".join(g["label"] for g in gaps[:5]) + ".")
    return "\n\n".join(parts), cites


def section_peers(s: Subject, uni: Universe, pillar: str | None) -> str:
    c = s.company
    peers = uni.peers(c)
    key = uni.peer_industry(c)
    industry = uni.industry_display.get(key, (c.industry or "").strip()) if key else ""
    p = pillar or "total"
    label = PILLARS[p][0]
    if not c.industry or len(peers) < 2:
        return (
            f"{c.name} has {'no industry set' if not c.industry else 'no other companies in its industry'} "
            "in the ratings dataset, so there is no peer group to compare against. Set an industry "
            "when adding the company, or ask about a named company instead (e.g. \"compare us with "
            "Tesla\")."
        )
    scored = sorted(
        (x for x in peers if _score(x, p) is not None), key=lambda x: -_score(x, p)
    )
    if not scored:
        return f"No {label.lower()} scores are available for {industry}."
    avg = sum(_score(x, p) for x in scored) / len(scored)
    top = "\n".join(
        f"{i}. {x.name} — {getattr(x.rating, f'{p}_grade')} ({_score(x, p):g})"
        + (" ← this company" if x.id == c.id else "")
        for i, x in enumerate(scored[:5], 1)
    )
    own = _score(c, p)
    if own is None:
        mine = (
            f"{c.name} has no imported rating, so it can't be ranked against these companies. "
            "The dataset holds only their ratings, not their emissions or workforce figures, so "
            "the list is context rather than a like-for-like comparison."
        )
        if s.has_data:
            mine += (
                f" On its own figures, {c.name} scores **"
                f"{overall_score(score_pillars(s.values, s.previous))}/100** on readiness for "
                f"FY {s.year}."
            )
    else:
        pos = next(i for i, x in enumerate(scored, 1) if x.id == c.id)
        rel = "above" if own > avg else "below" if own < avg else "level with"
        mine = (
            f"{c.name} ranks **#{pos} of {len(scored)}** in {industry} on {label.lower()} "
            f"score ({own:g}), {rel} the industry average of {avg:.0f}."
        )
    return f"{mine}\n\nTop {min(5, len(scored))} in {industry} ({label.lower()} score):\n{top}"


def section_leaderboard(uni: Universe, q: str, pillar: str | None) -> str:
    p = pillar or "total"
    label = PILLARS[p][0].lower()
    industry = uni.industry_in(q)
    pool = uni.industries.get(industry, []) if industry else uni.companies
    m = re.search(r" (?:top|best|bottom|worst|lowest) (\d{1,2}) ", q)
    n = min(int(m.group(1)), 20) if m else 5
    worst = _rx(q, r" (worst|lowest|bottom|weakest|poorest|least) ")
    scored = [x for x in pool if _score(x, p) is not None]
    if not scored:
        return "No rated companies match that."
    scored.sort(key=lambda x: _score(x, p), reverse=not worst)
    where = f"in {uni.industry_display[industry]}" if industry else f"across all {len(scored)} rated companies"
    rows = "\n".join(
        f"{i}. **{x.name}** ({(x.ticker or '').upper()}) — {getattr(x.rating, f'{p}_grade')}, "
        f"score {_score(x, p):g}"
        for i, x in enumerate(scored[:n], 1)
    )
    return (
        f"{'Lowest' if worst else 'Highest'} {label} ESG scores {where}:\n{rows}\n\n"
        "From the imported third-party ratings dataset."
    )


def section_compare(subjects: list[Subject], refs: list[str]) -> tuple[str, list[str]]:
    a, b = subjects[0], subjects[1]
    lines = [f"**{a.name} vs {b.name}**", "", "Imported ESG rating:"]
    ra, rb = rating_dict(a.company), rating_dict(b.company)
    for p, (label, _) in PILLARS.items():
        ga = (ra.get(p) or {}).get("grade")
        gb = (rb.get(p) or {}).get("grade")
        if ga is None and gb is None:
            continue
        sa = _score(a.company, p)
        sb = _score(b.company, p)
        lead = ""
        if sa is not None and sb is not None and sa != sb:
            lead = f" → {a.name if sa > sb else b.name} ahead"
        lines.append(
            f"• {label}: {ga or '—'}{f' ({sa:g})' if sa is not None else ''} vs "
            f"{gb or '—'}{f' ({sb:g})' if sb is not None else ''}{lead}"
        )
    if len(lines) == 3:
        lines.append("• Neither company has an imported rating.")
    cites: list[str] = []
    if a.has_data and b.has_data:
        ca, cb = a.calc(), b.calc()
        keys = [r.split(":", 1)[1] for r in refs if r.startswith("c:")] or [
            "totalCo2", "intensityPerEmployee", "renewableShare", "genderDiversity", "ltifr",
            "boardIndependence",
        ]
        rows = []
        for k in keys:
            if k in ca and k in cb:
                label, unit, _, _ = _CALC_ROWS[k]
                rows.append(f"• {label}: {_fmt(ca[k]['value'], unit)} vs {_fmt(cb[k]['value'], unit)}")
                cites.append(k)
        if rows:
            lines += ["", f"Saved figures (FY {a.year} vs FY {b.year}):", *rows]
    else:
        missing = [x.name for x in (a, b) if not x.has_data]
        lines += ["", f"No saved ESG figures for {' or '.join(missing)}, so only the ratings can be compared."]
    return "\n".join(lines), cites


def section_methodology() -> str:
    factors = "\n".join(
        f"• {f['key'].replace('_', ' ')}: {f['value']} {f['unit']} — {f['source']}"
        for f in EMISSION_FACTORS
    )
    formulas = "\n".join(f"• {_CALC_ROWS[k][0]} = {v}" for k, v in _CALC_FORMULA.items())
    return (
        "**How the numbers are calculated**\n" + formulas
        + "\n\n**Emission factors**\n" + factors
        + "\n\nScope 2 is location-based. Scope 3 is not calculated. Check the CEA grid factor "
        "against the latest CEA user guide before filing."
    )


def section_profile(s: Subject, uni: Universe) -> str:
    c = s.company
    rows = [
        ("Industry", (c.industry or "").strip() or None),
        ("Ticker", (c.ticker or "").upper() or None),
        ("Exchange", c.exchange),
        ("Country", c.country),
        ("Currency", c.currency),
        ("Employees", f"{c.employees:,}" if c.employees else None),
        ("Website", c.web_url),
        ("Rated peers in the dataset",
         str(sum(1 for x in uni.peers(c) if x.rating and x.id != c.id)) if c.industry else None),
        ("Years of ESG data saved", ", ".join(str(y) for y in s.years) or "none yet"),
    ]
    return f"**{c.name}**\n" + "\n".join(f"• {k}: {v}" for k, v in rows if v)


def section_draft(s: Subject, q: str) -> tuple[str, list[str]]:
    fw = "CSRD" if _has(q, "csrd", "esrs") else "BRSR"
    wanted = []
    for key, words in (
        ("executive_summary", ("executive summary", "summary", "exec summary")),
        ("approach", ("approach", "strategy")),
        ("environmental", ("environmental", "environment")),
        ("social", ("social",)),
        ("governance", ("governance",)),
        ("recommendations", ("recommendation", "priorities", "next year")),
    ):
        if _has(q, *words):
            wanted.append(key)
    if not wanted or _has(q, "full report", "whole report", "entire report", "all sections"):
        wanted = list(SECTION_TITLES)
    if not s.has_data:
        return _no_data_line(s), []
    out, cites = [], []
    for key in wanted:
        res = compose(key, s.ctx(), s.values, s.previous, fw)
        out.append(f"**{SECTION_TITLES[key]}**\n{res['body']}")
        cites.extend(res["groundedIn"])
    out.append(
        "_Draft built from saved figures. To keep it, open **Report**, choose the framework and "
        "click Draft — it can then be edited and exported as a PDF._"
    )
    return "\n\n".join(out), cites


HELP = (
    "I answer from the data in this app — no figure is estimated. Try:\n"
    "• **Figures:** \"What are our Scope 1 emissions?\", \"How much water did we withdraw?\", "
    "\"What is our CSR spend?\"\n"
    "• **Ratings and peers:** \"What is Tesla's social score?\", \"How do we compare to peers?\", "
    "\"Top 5 companies in Banking for governance\"\n"
    "• **Comparisons:** \"Compare Apple and Microsoft\"\n"
    "• **Readiness:** \"What data are we missing?\", \"How ready are we for BRSR?\"\n"
    "• **Advice:** \"What should we improve first?\", \"How did we change since last year?\"\n"
    "• **Drafting:** \"Draft an executive summary\", \"Write the governance section\"\n"
    "• **Concepts:** \"What is Scope 3?\", \"Explain double materiality\", \"How is LTIFR calculated?\""
)

HOWTO = (
    "**Adding a company and getting its ESG report:**\n"
    "1. Type the name in the search bar. If it isn't in the list, choose **Add \"…\" as a new "
    "company** (administrators only) and fill in the name and industry.\n"
    "2. Enter its figures on **Data entry**, or drop its annual/sustainability report on "
    "**Upload report** to extract them.\n"
    "3. The **Dashboard** recalculates emissions, intensity, diversity, safety and readiness "
    "straight away.\n"
    "4. Open **Report**, choose BRSR or CSRD, click **Draft all sections**, review, then "
    "**Export PDF**."
)


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

_DRAFT_RX = r" (draft|write|generate|compose|prepare|create) (me )?(an? |the |our )?(.* )?(summary|section|report|narrative|paragraph|recommendations|overview) "
_LEADER_RX = r" (best|top|highest|leading|leaders?|lowest|worst|bottom|weakest|strongest|most sustainable|least sustainable) "
_PEER_RX = r" (peers?|industry|sector|competitors?|benchmark|benchmarking|percentile|rank|ranking|ranked|average) "
_COMPARE_RX = r" (compare|comparison|versus|vs\.?|against|better than|worse than|difference between) "
_RATING_RX = r" (rating|rated|grade|graded|esg score|social score|governance score|environmental score|environment score|overall score|score) "


def answer(db: Session, question: str, company: Company | None, year: int | None) -> dict:
    """
    Answer one question. Returns {content, citations, companyId, companyName}
    where the company is the one the answer is about (it may be one the
    question named rather than the one selected).
    """
    q = _norm(question)
    uni = Universe(db)

    named = uni.find_named(question)
    if company is not None:
        named_other = [c for c in named if c.id != company.id]
    else:
        named_other = named

    # A year in the question picks that year's data.
    ym = re.search(r"\b(?:fy\s*)?(20\d\d)(?:\s*[-–]\s*(\d\d))?\b", question.lower())
    if ym:
        year = int(ym.group(1)) + (1 if ym.group(2) else 0)

    wants_compare = _rx(q, _COMPARE_RX) or _has(q, "and") and len(named) >= 2
    subjects: list[Subject] = []
    if wants_compare and len(named) >= 2:
        subjects = [load_subject(db, c, year) for c in named[:2]]
    elif wants_compare and company is not None and named_other:
        subjects = [load_subject(db, company, year), load_subject(db, named_other[0], year)]
    elif named_other:
        subjects = [load_subject(db, named_other[0], year)]
    elif company is not None:
        subjects = [load_subject(db, company, year)]

    reply = Reply()
    pillar = _pillar_in(q)
    refs = metric_keys_in(q)
    defs = glossary_hits(q)
    is_define = bool(_DEFINE_RX.search(q))
    own = _self_ref(q) or bool(named)

    # -- requests that need no company -------------------------------------
    if _rx(q, r"^ (hi|hello|hey|thanks|thank you|ok|okay)( there| you)?[ .!]*$"):
        who = f" about {subjects[0].name}" if subjects else ""
        reply.add(f"Hello — ask me anything{who}.\n\n{HELP}")
        return _done(reply, subjects)
    if _rx(q, r" (help|what can you do|what can i ask|how do you work|what do you know) "):
        reply.add(HELP)
        return _done(reply, subjects)
    if _rx(q, r" how (do|can|would) (i|we) (add|create|enter|upload|import|generate|get|make|export|download) ") or _rx(
        q, r" (new company|add a company|add company|upload a report|export pdf|download the report) "
    ):
        reply.add(HOWTO)
        if not _rx(q, r" (score|emission|rating) "):
            return _done(reply, subjects)
    if _rx(q, _LEADER_RX) and not _self_ref(q) and not named and (
        _rx(q, r" (compan(y|ies)|firms?|businesses|rated|ratings?|scores?|performers?|esg|which|who) ")
        or uni.industry_in(q)
    ):
        reply.add(section_leaderboard(uni, q, pillar))
        return _done(reply, [])
    if _rx(q, r" (methodology|emission factors?|how (is|are|do you) .*(calculat|comput|work)|formula|conversion factor) ") and not refs:
        reply.add(section_methodology())
        return _done(reply, subjects)

    # Concepts. "What is our Scope 1?" puts the figure first; "What is
    # Scope 1?" puts the definition first.
    if defs and (is_define or not subjects) and not (own and refs and not is_define):
        figures = None
        if subjects and refs and subjects[0].has_data and not _has(q, "scope 3", "scope three"):
            figures = section_metrics(subjects[0], refs[:4])
        if figures and own:
            reply.add(*figures)
        for title, text in defs[:2]:
            reply.add(f"**{title}** — {text}")
        if figures and not own:
            body, cites = figures
            reply.add(f"For {subjects[0].name}:\n" + body.split("\n", 1)[1], cites)
        elif subjects and defs[0][0] in ("BRSR", "CSRD", "ESRS"):
            reply.add(section_framework(subjects[0], "BRSR" if defs[0][0] == "BRSR" else "CSRD").split("\n\n", 1)[1])
        return _done(reply, subjects)

    if not subjects:
        if defs:
            for title, text in defs[:2]:
                reply.add(f"**{title}** — {text}")
            return _done(reply, [])
        reply.add(
            "Which company? Pick one in the search bar at the top, or name it in the question — "
            "e.g. \"How is Tesla doing on governance?\". Ask \"what is Scope 3?\" or similar for "
            "general ESG questions."
        )
        return _done(reply, [])

    s = subjects[0]

    # -- company questions --------------------------------------------------
    if len(subjects) == 2:
        body, cites = section_compare(subjects, refs)
        reply.add(body, cites)
        return _done(reply, subjects)

    if _rx(q, _DRAFT_RX):
        body, cites = section_draft(s, q)
        reply.add(body, cites)
        return _done(reply, subjects)

    topics = 0

    def take(text: str, cites: list[str] | None = None):
        nonlocal topics
        if topics < MAX_TOPICS:
            reply.add(text, cites)
            topics += 1

    if _rx(q, r" (what|which|whats|what's)( is| are)?( our| the| its| their| \w+'s)? (industry|sector|exchange|country|currency|ticker|website) ") or _rx(
        q, r" (profile|website|headquarter|who is|what does .* do) "
    ):
        take(section_profile(s, uni))
    elif _rx(q, _PEER_RX) or (_rx(q, _COMPARE_RX) and not named_other):
        take(section_peers(s, uni, pillar))
    if _rx(q, r" (readiness|internal score|our score|platform score|dashboard score) "):
        take(*section_readiness(s))
    elif _rx(q, _RATING_RX) and not _rx(q, _PEER_RX):
        take(section_rating(s, uni, pillar))
    if _rx(q, r" (gaps?|missing|incomplete|not (yet )?entered|still need|what data|which data|unreported|blank) "):
        take(*section_gaps(s))
    if _has(q, "brsr core"):
        take(section_brsr_core(s))
    elif _has(q, "brsr", "sebi", "ngrbc", "principle"):
        take(section_framework(s, "BRSR"))
    if _has(q, "csrd", "esrs", "double materiality", "europe", "eu"):
        take(section_framework(s, "CSRD"))
    if _rx(q, r" (improve|improvement|recommend|recommendation|priorit|prioritise|prioritize|should (we|i)|next steps?|actions?|focus|fix|weak|weakness|weaknesses|reduce|lower|cut|better) "):
        take(*section_recommendations(s))
    if _rx(q, r" (trend|trends|year on year|yoy|last year|previous year|prior year|over time|changed?|changes|progress|improved|worsened|increase[ds]?|decrease[ds]?) "):
        take(*section_trend(s))
    if refs and topics < MAX_TOPICS:
        body, cites = section_metrics(s, refs)
        take(body, cites)
    if _rx(q, r" (pillar|environmental performance|social performance|governance performance) ") and pillar and not reply.parts:
        _, letter = PILLARS[pillar]
        keys = [f"m:{m['key']}" for m in METRICS if m["pillar"] == letter][:6]
        keys += [f"c:{k}" for k, v in _CALC_ROWS.items() if v[3] == letter]
        take(*section_metrics(s, keys))
    if pillar and not reply.parts:
        # "How is our governance?" — the rating if there is one, and the
        # pillar's own figures if any were entered.
        if rating_dict(s.company).get("total", {}).get("grade"):
            take(section_rating(s, uni, pillar))
        if s.has_data:
            _, letter = PILLARS[pillar]
            keys = [f"c:{k}" for k, v in _CALC_ROWS.items() if v[3] == letter]
            keys += [f"m:{m['key']}" for m in METRICS if m["pillar"] == letter
                     and m["unit"] in ("yes/no", "%", "currency", "count")]
            body, cites = section_metrics(s, keys[:9])
            score = next(r for r in score_pillars(s.values, s.previous) if r["pillar"] == letter)
            take(body + f"\n\n{PILLARS[pillar][0]} readiness score: **{score['value']}/100**", cites)
        elif not reply.parts:
            take(section_rating(s, uni, pillar))
    if not reply.parts and (
        _rx(q, r" (summary|summarise|summarize|overview|how (is|are) .* doing|how are we doing|performance|snapshot|tell me about|report card|status|esg report|everything|show( me)?|about|look up|lookup|details?) ")
        or len(q.split()) <= 4 and named
    ):
        take(*section_overview(s, uni))

    if not reply.parts:
        body, cites = section_overview(s, uni)
        reply.add(
            "I couldn't match that to a specific figure, so here is the overview.\n\n" + body, cites
        )
        reply.add(
            "Ask about a metric (\"water withdrawn\", \"Scope 2\", \"board independence\"), the "
            "rating, peers, gaps, BRSR/CSRD readiness, trends, recommendations — or type **help**."
        )
    return _done(reply, subjects)


def _done(reply: Reply, subjects: list[Subject]) -> dict:
    s = subjects[0] if subjects else None
    return {
        "content": "\n\n".join(reply.parts),
        "citations": reply.citations[:12],
        "companyId": s.company.id if s else None,
        "companyName": s.company.name if s else None,
    }
