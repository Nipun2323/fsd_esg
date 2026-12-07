"""
Build the TDP demo pack: input files for a FICTIONAL company that show
Verdant ESG reading reports in several formats, merging them into one
dataset per year, and turning that into dashboard figures and a report.

    cd backend
    python -m scripts.make_demo_tdp            # writes ../docs/demo/TDP/

FY 2025 is split across three files in three formats (PDF report, Excel
HR sheet, CSV governance register). Together they state all 28 metrics.
FY 2024 is one PDF, so the dashboard has a prior year to compare with.

TDP and every figure here are made up for testing. They describe no
real company.
"""

from __future__ import annotations

import csv
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "docs" / "demo" / "TDP"

DISCLAIMER = (
    "FICTIONAL DEMO DATA. TDP is not a real company and these figures describe "
    "no real business. Created to test Verdant ESG."
)

# What the app should extract, in catalogue units. tests/test_demo_tdp.py
# checks every file against these.
FY2025_PDF = {
    "electricity_kwh": 12_480_000, "renewable_kwh": 3_960_000,
    "diesel_litres": 286_000, "petrol_litres": 31_500,
    "water_kl": 842_000, "water_recycled_kl": 291_000,
    "waste_total_t": 2_740, "waste_recycled_t": 1_986, "hazardous_waste_t": 84,
    "csr_spend": 32_000_000, "complaints_consumer": 22,
}
FY2025_XLSX = {
    "employees_total": 2_412, "employees_female": 798, "women_in_management_pct": 24,
    "training_hours": 52_800, "hours_worked": 5_520_000, "ltifr": 6,
    "attrition_pct": 11.8, "supplier_assessed_pct": 68,
}
FY2025_CSV = {
    "board_size": 9, "board_independent": 5, "board_female": 3,
    "anti_corruption_policy": 1, "whistleblower_policy": 1, "grievance_mechanism": 1,
    "board_esg_oversight": 1, "corruption_cases": 0, "data_breaches": 0,
}
FY2025 = {**FY2025_PDF, **FY2025_XLSX, **FY2025_CSV}

# The prior year: higher use, fewer women, one breach, and no board-level
# ESG oversight yet (so it is simply not stated).
FY2024 = {
    "electricity_kwh": 13_350_000, "renewable_kwh": 2_150_000,
    "diesel_litres": 341_000, "petrol_litres": 33_800,
    "water_kl": 905_000, "water_recycled_kl": 236_000,
    "waste_total_t": 2_910, "waste_recycled_t": 1_780, "hazardous_waste_t": 97,
    "csr_spend": 26_000_000, "complaints_consumer": 35,
    "employees_total": 2_296, "employees_female": 712, "women_in_management_pct": 21,
    "training_hours": 39_400, "hours_worked": 5_250_000, "ltifr": 11,
    "attrition_pct": 14.2, "supplier_assessed_pct": 52,
    "board_size": 9, "board_independent": 5, "board_female": 2,
    "anti_corruption_policy": 1, "whistleblower_policy": 1, "grievance_mechanism": 1,
    "corruption_cases": 0, "data_breaches": 1,
}

FILES = {
    "TDP_Sustainability_Report_FY2025.pdf": FY2025_PDF,
    "TDP_HR_and_Safety_Data_FY2025.xlsx": FY2025_XLSX,
    "TDP_Governance_Register_FY2025.csv": FY2025_CSV,
    "TDP_Sustainability_Report_FY2024.pdf": FY2024,
}


# ---------------------------------------------------------------- PDF

def _pdf(path: Path, year: int, sections: list[tuple[str, list[str]]], kpis: list[tuple[str, str]],
         table: list[tuple[str, str, str]]) -> None:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)

    green = colors.HexColor("#1f6f4a")
    pale = colors.HexColor("#e8f3ec")
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=10.5, leading=15, alignment=TA_LEFT)
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], textColor=green, fontSize=18, spaceAfter=8)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], textColor=green, fontSize=13, spaceBefore=10)
    small = ParagraphStyle("s", parent=body, fontSize=8.5, leading=11, textColor=colors.grey)

    def page(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(green)
        canvas.rect(0, A4[1] - 12 * mm, A4[0], 12 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 9)
        canvas.drawString(18 * mm, A4[1] - 7.5 * mm, f"TDP  |  Sustainability Report FY {year}")
        canvas.setFillColor(colors.HexColor("#b03a2e"))
        canvas.setFont("Helvetica-Bold", 7.5)
        canvas.drawCentredString(A4[0] / 2, 8 * mm, DISCLAIMER)
        canvas.setFillColor(colors.grey)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 18 * mm, 13 * mm, f"Page {doc.page}")
        canvas.restoreState()

    story = [
        Spacer(1, 40 * mm),
        Paragraph("TDP", ParagraphStyle("logo", parent=h1, fontSize=44, leading=50)),
        Paragraph(f"Sustainability Report FY {year}", ParagraphStyle("t", parent=h1, fontSize=24, leading=30)),
        Paragraph(f"Reporting period: 1 April {year - 1} to 31 March {year}. "
                  "Precision machinery and components. Pune, India.", body),
        Spacer(1, 12 * mm),
    ]
    tiles = Table([[Paragraph(f"<font size=17 color='#1f6f4a'><b>{v}</b></font><br/>{k}", body)
                    for k, v in kpis]], colWidths=[43 * mm] * len(kpis))
    tiles.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), pale),
                               ("BOX", (0, 0), (-1, -1), 0.5, green),
                               ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.white),
                               ("TOPPADDING", (0, 0), (-1, -1), 8),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story += [tiles, Spacer(1, 30 * mm),
              Paragraph(f"<font color='#b03a2e'><b>{DISCLAIMER}</b></font>", body), PageBreak()]

    for title, paras in sections:
        story.append(Paragraph(title, h1 if title[0].isdigit() else h2))
        story += [Paragraph(p, body) for p in paras]

    story.append(Spacer(1, 6 * mm))
    t = Table([("Indicator", "Unit", f"FY {year}"), *table], colWidths=[95 * mm, 30 * mm, 35 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), green),
                           ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                           ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                           ("FONTSIZE", (0, 0), (-1, -1), 9),
                           ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, pale]),
                           ("ALIGN", (2, 1), (2, -1), "RIGHT"),
                           ("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
    story.append(KeepTogether([
        Paragraph("Data summary", h2), t, Spacer(1, 4 * mm),
        Paragraph("Figures are for the full reporting period and cover all TDP sites.", small)]))

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=22 * mm, bottomMargin=22 * mm, title=f"TDP Sustainability Report FY {year}",
                      author="TDP (fictional demo company)").build(story, onFirstPage=page, onLaterPages=page)


def _f(n: float) -> str:
    return f"{n:,.0f}" if float(n).is_integer() else f"{n:,}"


def _env_sections(v: dict, year: int, opening: str) -> list[tuple[str, list[str]]]:
    share = v["renewable_kwh"] / (v["electricity_kwh"] + v["renewable_kwh"]) * 100
    return [
        ("1. Message from the Managing Director", [
            opening,
            "This report sets out our environmental, social and governance performance for the year. "
            "It is prepared with reference to SEBI's Business Responsibility and Sustainability "
            "Reporting (BRSR) format, and the figures in it feed directly into our ESG reporting system.",
        ]),
        ("2. About TDP", [
            "TDP designs and manufactures precision machine components and assemblies for the "
            "automotive, agricultural and industrial equipment sectors. We operate three plants in "
            "Maharashtra and Gujarat and a central design office in Pune.",
        ]),
        ("3. Environment", []),
        ("Energy", [
            f"Grid electricity purchased during the year was {_f(v['electricity_kwh'])} kWh across all "
            f"three plants, and renewable electricity from rooftop solar and a green power purchase "
            f"agreement supplied a further {_f(v['renewable_kwh'])} kWh. Renewable sources therefore "
            f"met about {share:.0f} percent of our electricity needs.",
            f"Diesel consumed by backup generators and site forklifts was {_f(v['diesel_litres'])} litres, "
            f"and petrol used by the company vehicle fleet was {_f(v['petrol_litres'])} litres.",
        ]),
        ("Water", [
            f"Total water withdrawal was {_f(v['water_kl'])} kL, drawn from municipal supply and "
            f"borewells. Water recycled through our effluent treatment plants came to "
            f"{_f(v['water_recycled_kl'])} kL and was reused for cooling and landscaping.",
        ]),
        ("Waste", [
            f"Total waste generated was {_f(v['waste_total_t'])} tonnes, mostly metal swarf, packaging "
            f"and used coolant. Waste diverted from landfill through recycling and co-processing was "
            f"{_f(v['waste_recycled_t'])} tonnes. Hazardous waste sent to authorised disposal "
            f"facilities was {_f(v['hazardous_waste_t'])} tonnes.",
        ]),
    ]


def _community(v: dict, year: int) -> tuple[str, list[str]]:
    crore = v["csr_spend"] / 10_000_000
    return ("4. Community and customers", [
        f"Our CSR expenditure for FY {year} was INR {crore:g} crore, directed to skills training at "
        "local industrial training institutes, school sanitation and a rural drinking water scheme.",
        f"We received {_f(v['complaints_consumer'])} consumer complaints during the year, all of them "
        "about delivery times or component finish, and resolved them within our 30-day service standard.",
    ])


def _kpis(v: dict) -> list[tuple[str, str]]:
    # Shares, not raw figures: a tile reads "<value> <label>", and a raw
    # figure there could be mistaken for the next tile's metric.
    pct = lambda a, b: f"{a / b * 100:.0f}%"  # noqa: E731
    return [("of electricity from renewables", pct(v["renewable_kwh"], v["electricity_kwh"] + v["renewable_kwh"])),
            ("of water withdrawn is recycled", pct(v["water_recycled_kl"], v["water_kl"])),
            ("of waste kept out of landfill", pct(v["waste_recycled_t"], v["waste_total_t"])),
            ("INR crore invested in communities", f"{v['csr_spend'] / 10_000_000:g}")]


def _env_table(v: dict) -> list[tuple[str, str, str]]:
    return [
        ("Grid electricity", "kWh", _f(v["electricity_kwh"])),
        ("Renewable electricity", "kWh", _f(v["renewable_kwh"])),
        ("Diesel", "litres", _f(v["diesel_litres"])),
        ("Petrol", "litres", _f(v["petrol_litres"])),
        ("Water withdrawn", "kL", _f(v["water_kl"])),
        ("Water recycled", "kL", _f(v["water_recycled_kl"])),
        ("Waste generated", "tonnes", _f(v["waste_total_t"])),
        ("Waste diverted from landfill", "tonnes", _f(v["waste_recycled_t"])),
        ("Hazardous waste", "tonnes", _f(v["hazardous_waste_t"])),
        ("CSR spend", "INR crore", f"{v['csr_spend'] / 10_000_000:g}"),
        ("Consumer complaints", "count", _f(v["complaints_consumer"])),
    ]


def build_fy2025_pdf(path: Path) -> None:
    v = FY2025_PDF
    sections = _env_sections(v, 2025, (
        "FY 2025 was the year we put our sustainability programme on a firm footing. We cut grid "
        "electricity use, almost doubled renewable supply, and created a Sustainability Committee of "
        "the Board. Workforce, safety and governance data for the year are published in our separate "
        "HR and Safety data sheet and Governance Register."))
    sections.append(_community(v, 2025))
    _pdf(path, 2025, sections,
         kpis=_kpis(v),
         table=_env_table(v))


def build_fy2024_pdf(path: Path) -> None:
    v = FY2024
    sections = _env_sections(v, 2024, (
        "FY 2024 was our first year of structured ESG data collection across all three plants. "
        "This report brings our environmental, workforce and governance figures together in one place."))
    sections.append(_community(v, 2024))
    sections += [
        ("5. Our people and safety", [
            f"Total employees at year end were {_f(v['employees_total'])}, of whom "
            f"{_f(v['employees_female'])} are female employees. Women in management held "
            f"{v['women_in_management_pct']}% of management positions.",
            f"Training hours delivered to employees totalled {_f(v['training_hours'])}, covering "
            f"technical skills, quality and safety. Total hours worked were {_f(v['hours_worked'])}, and there were "
            f"{_f(v['ltifr'])} lost-time injuries, which we investigated and acted on.",
            f"Employee attrition was {v['attrition_pct']}% for the year.",
            f"{v['supplier_assessed_pct']}% of our tier one suppliers were assessed on environmental "
            "and social criteria.",
        ]),
        ("6. Governance", [
            f"The Board comprises {v['board_size']} directors. Of these, {v['board_independent']} are "
            f"independent and {v['board_female']} are women.",
            "An anti-corruption policy is in force across the company, and a whistleblower mechanism "
            "is in place under the oversight of the Audit Committee. A grievance mechanism is in place "
            "for employees, contract workers and neighbouring communities.",
            f"There were no confirmed cases of corruption during the year. There was "
            f"{v['data_breaches']} data breach, a misdirected email containing supplier bank details, "
            "which was contained the same day and reported to the affected suppliers.",
        ]),
    ]
    _pdf(path, 2024, sections,
         kpis=_kpis(v),
         table=_env_table(v))


# ---------------------------------------------------------------- XLSX

def build_fy2025_xlsx(path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    v = FY2025_XLSX
    wb = Workbook()
    head = PatternFill("solid", fgColor="1F6F4A")
    sheets = {
        "Workforce": [
            ("Total employees:", v["employees_total"], "headcount", "Permanent employees at 31 March 2025"),
            ("Female employees:", v["employees_female"], "headcount", "Permanent employees at 31 March 2025"),
            ("Women in management:", v["women_in_management_pct"], "%", "Share of management positions"),
            ("Attrition rate:", v["attrition_pct"], "%", "Voluntary and involuntary leavers"),
            ("Training hours delivered:", v["training_hours"], "hours", "Technical, quality and safety"),
        ],
        "Health & Safety": [
            ("Total hours worked:", v["hours_worked"], "hours", "Employees and contract workers"),
            ("Lost-time injuries:", v["ltifr"], "count", "Injuries causing one or more lost shifts"),
        ],
        "Supply chain": [
            ("Tier-one suppliers assessed on ESG criteria:", v["supplier_assessed_pct"], "%",
             "Share of tier-one spend covered by assessments"),
        ],
    }
    first = True
    for title, rows in sheets.items():
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = title
        ws.append(["TDP | HR and Safety Data | FY 2025 (1 April 2024 to 31 March 2025)"])
        ws.append([DISCLAIMER])
        ws.append([])
        ws.append(["Indicator", "FY2025", "Unit", "Scope"])
        ws["A1"].font = Font(bold=True, size=13, color="1F6F4A")
        ws["A2"].font = Font(bold=True, color="B03A2E")
        for c in ws[4]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = head
        for r in rows:
            ws.append(list(r))
            ws.cell(ws.max_row, 2).number_format = "#,##0.0" if isinstance(r[1], float) else "#,##0"
        for col, w in zip("ABCD", (46, 14, 12, 46)):
            ws.column_dimensions[col].width = w
        for row in ws.iter_rows(min_row=5):
            row[1].alignment = Alignment(horizontal="right")
    wb.properties.creator = "TDP (fictional demo company)"
    wb.save(path)


# ---------------------------------------------------------------- CSV

def build_fy2025_csv(path: Path) -> None:
    v = FY2025_CSV
    rows = [
        ("Area", "Disclosure", "Owner"),
        ("Note", DISCLAIMER, ""),
        ("Board composition",
         f"The Board comprises {v['board_size']} directors; {v['board_independent']} are independent "
         f"and {v['board_female']} are women.", "Company Secretary"),
        ("ESG oversight",
         "Board-level ESG oversight is provided by the Sustainability Committee, created in FY 2025 "
         "and chaired by an independent director.", "Company Secretary"),
        ("Anti-corruption",
         "An anti-corruption policy is in force and applies to all employees, agents and suppliers.",
         "Chief Compliance Officer"),
        ("Whistleblowing",
         "A whistleblower mechanism is in place with an independent hotline reporting to the Audit "
         "Committee.", "Chief Compliance Officer"),
        ("Grievances",
         "A grievance mechanism is in place for employees, contract workers and neighbouring "
         "communities.", "Head of HR"),
        ("Corruption incidents", "There were no confirmed cases of corruption in FY 2025.",
         "Chief Compliance Officer"),
        ("Data privacy", "There were zero data breaches in FY 2025.", "Chief Information Officer"),
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)


def build(out: Path = OUT) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    builders = {
        "TDP_Sustainability_Report_FY2025.pdf": build_fy2025_pdf,
        "TDP_HR_and_Safety_Data_FY2025.xlsx": build_fy2025_xlsx,
        "TDP_Governance_Register_FY2025.csv": build_fy2025_csv,
        "TDP_Sustainability_Report_FY2024.pdf": build_fy2024_pdf,
    }
    paths = []
    for name, fn in builders.items():
        fn(out / name)
        paths.append(out / name)
    return paths


if __name__ == "__main__":
    for p in build():
        print(p)
