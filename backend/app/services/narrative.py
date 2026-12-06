"""
Report sections, written from the company's own figures. (The
assistant's answers live in `app.services.assistant`.)

They are templates over the saved and calculated values, so they cannot
invent a number: a figure that has not been entered is reported as
missing rather than estimated.
"""

from app.catalogue import METRICS_BY_KEY
from app.services.calculator import (
    calculate,
    find_gaps,
    format_value,
    overall_score,
    score_pillars,
)


SECTION_TITLES = {
    "executive_summary": "Executive summary",
    "approach": "Our approach to sustainability",
    "environmental": "Environmental performance",
    "social": "Social performance",
    "governance": "Governance and business conduct",
    "recommendations": "Priorities for the coming year",
}


def _pct_change(cur: float, prev: float | None) -> str | None:
    if prev is None or prev == 0:
        return None
    d = ((cur - prev) / prev) * 100
    if abs(d) < 0.5:
        return "unchanged year on year"
    return f"{'up' if d > 0 else 'down'} {abs(d):.1f}% year on year"


def compose(
    section: str, company: dict, values: dict, previous: dict | None, framework: str
) -> dict:
    calc = calculate(values, previous)
    by = {c["key"]: c for c in calc}
    grounded: list[str] = []

    def say(key: str) -> str | None:
        m = by.get(key)
        if not m:
            return None
        grounded.append(key)
        amount = (
            format_value(m["value"], m["unit"])
            if m["unit"] == "%"
            else f"{format_value(m['value'], m['unit'])} {m['unit']}"
        )
        change = _pct_change(m["value"], m.get("previous"))
        return f"{amount}{f' ({change})' if change else ''}"

    standard = "SEBI's BRSR format" if framework == "BRSR" else "the ESRS under CSRD"
    name = company.get("name", "The company")
    lines: list[str] = []

    if section == "executive_summary":
        sector = company.get("sector")
        emp = company.get("employees")
        lines.append(
            f"{name} is a business"
            + (f" in the {sector.strip().lower()} sector" if sector else "")
            + (f" employing {emp:,} people" if emp else "")
            + ". "
            + f"This report covers FY {company.get('year')} and is structured against {standard}."
        )
        if (v := say("totalCo2")):
            if "scope1" in by and "scope2" in by:
                lines.append(
                    f"Total greenhouse gas emissions for the year were {v}, combining "
                    "Scope 1 fuel combustion with Scope 2 purchased electricity."
                )
            else:
                present, absent = (
                    ("Scope 1", "Scope 2 (purchased electricity)")
                    if "scope1" in by
                    else ("Scope 2", "Scope 1 (fuel combustion)")
                )
                lines.append(
                    f"Reported greenhouse gas emissions were {v}, covering {present} only. "
                    f"{absent} has not been reported, so this total understates the "
                    "footprint."
                )
        if (v := say("renewableShare")):
            lines.append(f"Renewable sources supplied {v} of total energy consumed.")
        if (v := say("genderDiversity")):
            lines.append(f"Women made up {v} of the workforce.")
        scores = score_pillars(values, previous)
        lines.append(
            "Internal readiness scores stand at "
            + ", ".join(f"{s['label']} {s['value']}" for s in scores)
            + f", an overall {overall_score(scores)} out of 100. These are this platform's "
            "own completeness-and-performance indicators, not a third-party ESG rating."
        )
        high = [g for g in find_gaps(values) if g["severity"] == "high"]
        if high:
            lines.append(
                f"{len(high)} high-priority data "
                + ("point remains" if len(high) == 1 else "points remain")
                + " unreported and flagged in the compliance view."
            )

    elif section == "approach":
        lines.append(
            f"{name} reports against {standard}. This report covers financial year "
            f"{company.get('year')} and consolidates the environmental, social and "
            "governance figures recorded for the business over that period."
        )
        lines.append(
            "Greenhouse gas emissions are reported as Scope 1, covering fuel combusted "
            "on site and in owned vehicles, and Scope 2, covering purchased "
            "electricity on a location-based method. Scope 3 value-chain emissions are "
            "outside the boundary of this report and are not calculated."
        )
        if framework == "BRSR":
            lines.append(
                "The BRSR format is organised in three sections: Section A general "
                "disclosures, Section B management and process disclosures, and "
                "Section C principle-wise performance against the nine principles of "
                "the National Guidelines on Responsible Business Conduct. Section C "
                "separates essential indicators, which are mandatory, from leadership "
                "indicators, which are voluntary."
            )
        else:
            lines.append(
                "The European Sustainability Reporting Standards comprise twelve "
                "standards in the first set: two cross-cutting and ten topical. Only "
                "ESRS 2 applies unconditionally; which topical standards apply depends "
                "on a double-materiality assessment, which has not been performed for "
                "this report."
            )
        lines.append(
            "Figures in this report are drawn from the company's own records. They have "
            "not been externally assured, and should be reviewed by a competent person "
            "before being relied upon for a regulatory filing."
        )

    elif section == "environmental":
        s1, s2 = say("scope1"), say("scope2")
        if s1 or s2:
            lines.append(
                f"Scope 1 emissions were {s1 or 'not reported'} and Scope 2 "
                f"{s2 or 'not reported'}. Scope 2 is calculated on a location-based method "
                "using the CEA grid factor for India; the factor and its vintage are "
                "recorded in Settings so the figure can be reproduced."
            )
        en, ren = say("totalEnergy"), say("renewableShare")
        if en:
            gj = by["totalEnergy"]["value"] * 0.0036  # 1 kWh = 3.6 MJ
            lines.append(
                f"Total energy consumed was {en}"
                + (f" ({gj:,.0f} GJ, the unit BRSR Principle 6 reports in)"
                   if framework == "BRSR" else "")
                + (f", of which {ren} came from renewable sources" if ren else "")
                + ". The total counts grid and renewable electricity and the diesel and "
                "petrol burned on site."
            )
        w, wr = say("waterIntensity"), say("waterRecycledShare")
        if w:
            lines.append(
                f"Water intensity was {w}"
                + (f", with {wr} of withdrawal recycled or reused" if wr else "")
                + "."
            )
        if (wd := say("wasteDivertedShare")):
            lines.append(f"{wd} of waste generated was diverted from disposal.")
        lines.append(
            "These figures support Principle 6 essential indicators in Section C of the BRSR."
            if framework == "BRSR"
            else "These figures support ESRS E1, E3 and E5, subject to those topics being "
            "material under your double-materiality assessment."
        )

    elif section == "social":
        if (d := say("genderDiversity")):
            lines.append(f"Women represented {d} of total headcount.")
        if (t := say("trainingPerEmployee")):
            lines.append(f"The business delivered {t} of training per employee across the year.")
        if (l := say("ltifr")):
            lines.append(
                f"The lost-time injury frequency rate was {l}, expressed per one million "
                "hours worked."
            )
        if isinstance(values.get("attrition_pct"), (int, float)):
            grounded.append("attrition_pct")
            lines.append(f"Voluntary attrition stood at {values['attrition_pct']}%.")
        lines.append(
            "These disclosures map to Principles 3, 5 and 8 of the NGRBC as reflected in "
            "Section C."
            if framework == "BRSR"
            else "These disclosures map to ESRS S1 own workforce, with value-chain workers "
            "covered under S2 where material."
        )

    elif section == "governance":
        bi, bd = say("boardIndependence"), say("boardDiversity")
        if bi:
            lines.append(
                f"Independent directors made up {bi} of the board"
                + (f", and women {bd}" if bd else "")
                + "."
            )
        held, absent = [], []
        for k in (
            "anti_corruption_policy",
            "whistleblower_policy",
            "grievance_mechanism",
            "board_esg_oversight",
        ):
            label = METRICS_BY_KEY[k]["label"]
            if values.get(k) == 1:
                held.append(label)
                grounded.append(k)
            elif values.get(k) == 0:
                absent.append(label)
                grounded.append(k)
        if held:
            lines.append(f"The following are in force: {', '.join(held)}.")
        if absent:
            lines.append(
                f"Not yet in place: {', '.join(absent)}. Each is a named expectation under "
                "both frameworks and should be prioritised."
            )
        if isinstance(values.get("corruption_cases"), (int, float)):
            grounded.append("corruption_cases")
            lines.append(
                f"{int(values['corruption_cases'])} confirmed corruption incidents were "
                "recorded during the period."
            )
        lines.append(
            "Governance content sits in Section B management and process disclosures and "
            "under Principle 1 in Section C."
            if framework == "BRSR"
            else "Governance content sits in ESRS 2 general disclosures and ESRS G1 "
            "business conduct."
        )

    else:  # recommendations
        recs: list[str] = []
        high = [g for g in find_gaps(values) if g["severity"] == "high"]
        if high:
            recs.append(
                ("Close the high-priority data gap first — " if len(high) == 1
                 else f"Close the {len(high)} high-priority data gaps first — ")
                + ", ".join(g["label"].lower() for g in high[:3])
                + ". Without them the mandatory disclosures cannot be completed."
            )
        if (r := by.get("renewableShare")) and r["value"] < 30:
            grounded.append("renewableShare")
            recs.append(
                f"Renewable share is {r['value']:.1f}%. A rooftop solar or open-access power "
                "purchase agreement is the usual next step at this scale and moves Scope 2 "
                "directly."
            )
        if (w := by.get("wasteDivertedShare")) and w["value"] < 60:
            grounded.append("wasteDivertedShare")
            recs.append(
                f"Waste diversion is {w['value']:.1f}%. Segregation at source is the cheapest "
                "lever before any processing investment."
            )
        if (l := by.get("ltifr")) and l["value"] > 2:
            grounded.append("ltifr")
            recs.append(
                f"An LTIFR of {l['value']:.2f} is high enough to warrant a documented "
                "root-cause review of each incident."
            )
        if values.get("whistleblower_policy") == 0:
            recs.append(
                "Adopt a whistleblower mechanism. It is low cost, and both frameworks ask "
                "about it directly."
            )
        if not recs:
            recs.append(
                "No material gaps were detected in the reported set. Focus the coming year "
                "on assurance readiness and value-chain data."
            )
        return {
            "body": "\n\n".join(f"{i}. {r}" for i, r in enumerate(recs, 1)),
            "groundedIn": sorted(set(grounded)),
        }

    return {"body": "\n\n".join(lines), "groundedIn": sorted(set(grounded))}
