"""
All model calls live here. This is `ai_service.py` from the outline.

Three jobs:
  1. extract_metrics  — pull ESG figures out of an uploaded report
  2. generate_section — write one section of a BRSR/CSRD report
  3. chat             — answer a question about a company's own data

Every one degrades to a deterministic fallback when no API key is set,
and says so via the `used_ai` flag it returns. Nothing invents a figure:
the prompts pass the real numbers and forbid inventing others, and the
fallbacks are templates over the same numbers.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.catalogue import METRICS, METRICS_BY_KEY
from app.config import settings
from app.services import compliance
from app.services.calculator import (
    calculate,
    find_gaps,
    format_value,
    overall_score,
    score_pillars,
)

log = logging.getLogger(__name__)

_client = None


def _get_client():
    """Lazily build the Gemini client. Returns None when no key is configured."""
    global _client
    if not settings.ai_enabled:
        return None
    if _client is None:
        from google import genai
        from google.genai import types

        _client = genai.Client(
            api_key=settings.gemini_api_key,
            # The SDK retries internally with backoff. Left unbounded, a
            # throttled key turns one request into a very long block.
            http_options=types.HttpOptions(
                timeout=settings.gemini_timeout_seconds * 1000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
    return _client


# Set to the model that last answered, so status reports what is really
# serving rather than what was configured.
_active_model: str | None = None


def ai_status() -> dict:
    return {
        "enabled": settings.ai_enabled,
        "model": (_active_model or settings.gemini_model) if settings.ai_enabled else None,
        "provider": "google-gemini",
        "note": (
            "Live model responses."
            if settings.ai_enabled
            else "No GEMINI_API_KEY set — responses are deterministic templates "
            "built from your saved figures. Get a free key at "
            "https://aistudio.google.com/app/apikey"
        ),
    }


def _generate(prompt: str, *, system: str | None = None, json_mode: bool = False) -> str | None:
    """
    One call to Gemini, trying each model in the chain.

    Google retires model names (404) and throttles under load (503), so
    a single hard-coded model is a liability. Both of those move on to
    the next candidate; anything else is that model's own failure and
    stops the chain. Returns None when nothing answers, and the caller
    falls back to the deterministic path.
    """
    global _active_model

    client = _get_client()
    if client is None:
        return None

    from google.genai import types

    cfg = types.GenerateContentConfig(
        system_instruction=system,
        temperature=0.2,
        response_mime_type="application/json" if json_mode else "text/plain",
    )

    # Whatever answered last time goes first — it is the one known to work.
    chain = settings.gemini_model_chain
    if _active_model and _active_model in chain:
        chain = [_active_model] + [m for m in chain if m != _active_model]

    for model in chain:
        try:
            resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
            text = (resp.text or "").strip()
            if not text:
                continue
            if _active_model != model:
                log.info("Gemini answering on %s", model)
                _active_model = model
            return text
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            log.warning("Gemini %s failed (%s): %s", model, type(exc).__name__, text[:200])

            # A quota error is account-wide on the free tier, so walking
            # the rest of the chain only multiplies the wait before the
            # same fallback is reached.
            if status == 429 or "RESOURCE_EXHAUSTED" in text or "429" in text:
                log.warning("Gemini quota exhausted — using the deterministic fallback.")
                return None

            if not (status in (404, 503) or "NOT_FOUND" in text or "UNAVAILABLE" in text):
                break

    log.warning("No Gemini model answered; using the deterministic fallback.")
    return None


# ---------------------------------------------------------------------
# 1. Metric extraction from an uploaded report
# ---------------------------------------------------------------------

_EXTRACT_SYSTEM = """You extract ESG figures from a company's own report.

Rules you must not break:
- Report ONLY values that appear in the document. Never estimate, infer
  or carry over a figure from general knowledge.
- If a metric is absent, omit its key entirely. Never write 0 for a
  figure that was not reported — an unmeasured value and a measured zero
  are different claims.
- Units matter. Convert to the unit named for each key. If a document
  gives a figure in a unit you cannot convert with certainty, omit it.
- "ltifr" is the NUMBER of lost-time injuries, not the LTIFR rate. If
  the document gives only a rate, omit "ltifr".
- Use the reporting year's figure, not a prior-year comparative.
- Return strictly valid JSON, no commentary."""


def _metric_spec() -> str:
    lines = []
    for m in METRICS:
        kind = "1 for yes, 0 for no" if m["kind"] == "boolean" else m["unit"]
        lines.append(f'  "{m["key"]}": {kind}  // {m["label"]}')
    return "\n".join(lines)


def extract_metrics(document_text: str, company_name: str, year: int | None) -> dict:
    """
    Returns {values, note, used_ai}. `values` holds only metrics actually
    found; absent metrics are omitted rather than zeroed.
    """
    text = document_text.strip()
    if not text:
        return {"values": {}, "note": "The document contained no readable text.", "used_ai": False}

    # Cap the prompt — reports can run to hundreds of pages.
    excerpt = text[:120_000]

    prompt = f"""Extract ESG figures for {company_name}{f" for financial year {year}" if year else ""}.

Return JSON of this exact shape:
{{
  "values": {{ "<metric_key>": <number>, ... }},
  "note": "<one sentence on coverage and anything ambiguous>"
}}

Allowed metric keys and their required units:
{_metric_spec()}

Document:
---
{excerpt}
---"""

    raw = _generate(prompt, system=_EXTRACT_SYSTEM, json_mode=True)
    if raw:
        parsed = _parse_extraction(raw)
        if parsed is not None:
            return {**parsed, "used_ai": True}

    fallback = _regex_extract(text)
    return {
        "values": fallback,
        "note": (
            f"Pattern matching found {len(fallback)} metric(s). "
            "This is the no-API-key fallback and is far less capable than the model — "
            "set GEMINI_API_KEY for proper extraction, and review every figure."
        ),
        "used_ai": False,
    }


def _parse_extraction(raw: str) -> dict | None:
    try:
        blob = json.loads(_strip_fences(raw))
    except json.JSONDecodeError:
        return None
    if not isinstance(blob, dict):
        return None

    values: dict[str, float] = {}
    for key, val in (blob.get("values") or {}).items():
        if key not in METRICS_BY_KEY:
            continue
        if isinstance(val, str):
            val = val.replace(",", "").strip()
        try:
            num = float(val)
        except (TypeError, ValueError):
            continue
        if num != num:  # NaN
            continue
        if METRICS_BY_KEY[key]["kind"] == "boolean":
            num = 1.0 if num >= 0.5 else 0.0
        values[key] = num

    note = blob.get("note")
    return {
        "values": values,
        "note": str(note)[:600] if note else f"Extracted {len(values)} metric(s).",
    }


def _strip_fences(s: str) -> str:
    s = s.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    return s.strip()


# Last-resort extraction when no model is available. Deliberately narrow:
# a figure is taken only when the words around it say what it is, and it
# is labelled as low-confidence everywhere it surfaces. A miss is better
# than a wrong number, so ambiguous phrasings are left for the model.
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
    low = " ".join(text.lower().split())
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


# ---------------------------------------------------------------------
# 2. Report narrative
# ---------------------------------------------------------------------

SECTION_TITLES = {
    "executive_summary": "Executive summary",
    "approach": "Our approach to sustainability",
    "environmental": "Environmental performance",
    "social": "Social performance",
    "governance": "Governance and business conduct",
    "recommendations": "Priorities for the coming year",
}

# Roughly how long each section should run. The PDF is laid out for an
# 8-10 page report, and these budgets are what fill it.
SECTION_WORDS = {
    "executive_summary": 230,
    "approach": 200,
    "environmental": 280,
    "social": 240,
    "governance": 240,
    "recommendations": 260,
}

_REPORT_SYSTEM = """You write sections of a published corporate ESG report.

Rules you must not break:
- Use ONLY the figures supplied. Never invent, estimate, or round a
  number into a different one.
- If a figure is not supplied, do not mention it, and never imply the
  company reported it.
- Never claim an achievement the numbers do not support, and never
  describe a figure as good or industry-leading unless a supplied
  comparison shows it.

Style:
- The register of a professional annual report: measured, specific,
  written for an informed reader. Not marketing copy.
- Lead each paragraph with the substance. Explain what a figure means
  and what drove a change, not just that it changed.
- Separate paragraphs with a blank line. Three to five paragraphs.
- No headings. No markdown. No bullet symbols except where the section
  guidance explicitly asks for a numbered list."""


def generate_section(
    section: str,
    company: dict,
    values: dict,
    previous: dict | None,
    framework: str,
) -> dict:
    """Returns {body, groundedIn, used_ai}."""
    calc = calculate(values, previous)
    by_key = {c["key"]: c for c in calc}
    grounded = sorted(by_key)

    facts = _fact_sheet(company, calc, values, framework)
    standard = "SEBI's BRSR format" if framework == "BRSR" else "the ESRS under CSRD"

    guidance = {
        "executive_summary": (
            "Open by placing the company: sector, scale, the year under review. "
            "Then the headline environmental and social results and what moved "
            "year on year. Close on the state of reporting readiness and the "
            "most material gaps, stated plainly."
        ),
        "approach": (
            "Explain how the company approaches sustainability reporting and why "
            "this framework applies to it. Describe what is measured, the "
            "boundary of the reporting, and what is deliberately out of scope "
            "(Scope 3, and for CSRD the double-materiality assessment). Do not "
            "invent governance structures or commitments that the figures do not "
            "evidence."
        ),
        "environmental": (
            "Cover emissions, energy, water and waste in that order. State the "
            "calculation basis for Scope 2 and name the grid factor. Where a "
            "prior year exists, explain the direction of travel. Be explicit "
            "that Scope 3 is not calculated."
        ),
        "social": (
            "Cover workforce composition and gender diversity, training "
            "investment, and health and safety performance. Where attrition is "
            "supplied, discuss it. Treat safety figures seriously rather than "
            "in passing."
        ),
        "governance": (
            "Cover board composition and independence, then which policies are "
            "and are not in force. Name the absent ones plainly as gaps. Where "
            "corruption or data-breach counts are supplied, report them."
        ),
        "recommendations": (
            "Give a numbered list of four to six specific actions, each "
            "justified by a figure that was supplied. Order them by what moves "
            "the numbers most. No generic sustainability advice, and nothing "
            "that is not warranted by the data."
        ),
    }[section]

    words = SECTION_WORDS.get(section, 220)

    prompt = f"""Write the "{SECTION_TITLES[section]}" section of an ESG report
structured against {standard}.

{guidance}

Target length: about {words} words.

Figures available (use only these):
{facts}"""

    body = _generate(prompt, system=_REPORT_SYSTEM)
    if body:
        return {"body": body.strip(), "groundedIn": grounded, "used_ai": True}

    from app.services.fallback_narrative import compose

    return {
        **compose(section, company, values, previous, framework),
        "used_ai": False,
    }


def _fact_sheet(company: dict, calc: list[dict], values: dict, framework: str) -> str:
    lines = [
        f"Company: {company.get('name')}",
        f"Sector: {company.get('sector') or 'not recorded'}",
        f"Employees: {company.get('employees') or 'not recorded'}",
        f"Framework: {framework}",
    ]
    for c in calc:
        prev = f" (prior year {c['previous']})" if "previous" in c else ""
        lines.append(f"- {c['label']}: {format_value(c['value'], c['unit'])} {c['unit']}{prev}")

    for key in (
        "anti_corruption_policy",
        "whistleblower_policy",
        "grievance_mechanism",
        "board_esg_oversight",
    ):
        if key in (values or {}):
            label = METRICS_BY_KEY[key]["label"]
            lines.append(f"- {label}: {'yes' if values[key] == 1 else 'no'}")

    gaps = find_gaps(values)
    if gaps:
        lines.append(
            f"- Not reported ({len(gaps)} metrics): "
            + ", ".join(g["label"] for g in gaps[:8])
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------
# 3. Chatbot
# ---------------------------------------------------------------------

_CHAT_SYSTEM = """You are an ESG reporting assistant for a small business.

Rules you must not break:
- Answer ONLY from the company context supplied below. It is the single
  source of truth for this company's figures.
- If the context does not contain a figure, say plainly that it has not
  been entered. Never estimate one, and never fill a gap from general
  knowledge about the company or its industry.
- General knowledge about what BRSR or CSRD require is fine, but never
  present it as this company's data.
- Be brief and concrete. Lead with the number. Use **bold** for key
  figures and "• " for bullets.
- Never claim a readiness percentage means a report is ready to file."""


def chat(
    question: str,
    company: dict,
    values: dict,
    previous: dict | None,
    history: list[dict] | None = None,
) -> dict:
    """Returns {content, citations, used_ai}."""
    context = _chat_context(company, values, previous)

    convo = ""
    for turn in (history or [])[-6:]:
        who = "User" if turn.get("role") == "user" else "Assistant"
        convo += f"{who}: {turn.get('content', '')}\n"

    prompt = f"""Company context:
{context}

{f"Conversation so far:{chr(10)}{convo}" if convo else ""}
User: {question}"""

    body = _generate(prompt, system=_CHAT_SYSTEM)
    if body:
        return {
            "content": body.strip(),
            "citations": _citations_for(question, values),
            "used_ai": True,
        }

    from app.services.fallback_narrative import answer

    return {**answer(question, company, values, previous), "used_ai": False}


def _chat_context(company: dict, values: dict, previous: dict | None) -> str:
    calc = calculate(values, previous)
    scores = score_pillars(values, previous)
    gaps = find_gaps(values)

    lines = [
        f"Name: {company.get('name')}",
        f"Sector: {company.get('sector') or 'not recorded'}",
        f"Employees: {company.get('employees') or 'not recorded'}",
        f"Financial year: {company.get('year')}",
    ]

    # The imported dataset's third-party rating: grade, score and
    # percentile per pillar. For most companies it is the only data on
    # record, so leaving it out leaves the model nothing to answer from.
    rating = company.get("rating") or {}
    graded = [
        (label, rating.get(key))
        for key, label in (("environment", "Environmental"), ("social", "Social"),
                           ("governance", "Governance"), ("total", "Overall"))
        if (rating.get(key) or {}).get("grade") is not None
    ]
    if graded:
        asof = rating.get("as_of")
        lines.append(
            "Third-party ESG rating (imported dataset"
            + (f", last processed {asof}" if asof else "")
            + "; not a BRSR or CSRD disclosure):"
        )
        for label, r in graded:
            bits = [f"grade {r['grade']}"]
            if r.get("score") is not None:
                bits.append(f"score {r['score']:g}")
            if r.get("percentile") is not None:
                bits.append(f"percentile {r['percentile']:g}")
            lines.append(f"  - {label}: {', '.join(bits)}")

    if calc:
        lines.append("Calculated metrics:")
        for c in calc:
            prev = f" (prior year {c['previous']})" if "previous" in c else ""
            lines.append(f"  - {c['label']}: {format_value(c['value'], c['unit'])} {c['unit']}{prev}")
    else:
        lines.append(
            "No activity data has been entered or extracted for this company yet, "
            "so no emissions, water or waste figures exist."
        )

    lines.append(
        "Internal readiness (our own completeness-and-performance indicator, "
        "not a third-party rating): "
        + ", ".join(f"{s['label']} {s['value']}" for s in scores)
        + f", overall {overall_score(scores)}/100"
    )

    for fw in ("BRSR", "CSRD"):
        s = compliance.summarise(compliance.evaluate(values, fw), fw)
        lines.append(
            f"{fw}: {s['coverage']}% metric coverage across {s['mandatoryTracked']} of "
            f"{s['mandatoryTotal']} mandatory disclosures that have numeric metrics; "
            f"{s['narrative']} disclosures need narrative input."
        )

    if gaps:
        high = [g for g in gaps if g["severity"] == "high"]
        lines.append(
            f"Unreported metrics: {len(gaps)} ({len(high)} high priority) — "
            + ", ".join(g["label"] for g in gaps[:10])
        )

    lines.append(
        "Scope 2 uses the location-based method with the CEA grid factor "
        "0.727 kg CO2e/kWh (FY 2023-24). Scope 3 is not calculated."
    )
    return "\n".join(lines)


_TOPIC_KEYS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("emission", "co2", "carbon", "scope", "ghg"), ("totalCo2", "scope1", "scope2")),
    (("water",), ("waterIntensity", "waterRecycledShare")),
    (("waste", "circular"), ("wasteDivertedShare",)),
    (("diversity", "women", "gender"), ("genderDiversity", "boardDiversity")),
    (("safety", "injur", "ltifr", "accident"), ("ltifr",)),
    (("energy", "renewable"), ("totalEnergy", "renewableShare")),
]


def _citations_for(question: str, values: dict) -> list[str]:
    q = question.lower()
    calc_keys = {c["key"] for c in calculate(values)}
    for words, keys in _TOPIC_KEYS:
        if any(w in q for w in words):
            return [k for k in keys if k in calc_keys]
    return []
