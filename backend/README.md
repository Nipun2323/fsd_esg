# Backend — Verdant ESG API

FastAPI service behind the React frontend. Authentication, the company
database, report upload with rule-based figure extraction, BRSR/CSRD
evaluation, report drafting, PDF export, and the assistant.

## Run it

```bash
cd backend
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env                 # then edit it, see below
uvicorn app.main:app --reload        # first start imports the 722 companies
```

API on <http://localhost:8000>, interactive docs at
<http://localhost:8000/docs>.

**Default login: `Admin` / `12345`** — seeded on first start. These are
development credentials. Change `DEFAULT_ADMIN_PASSWORD` in `.env`
before this is reachable from anywhere but your own machine.

## Configuration

| Variable | Default | Does |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./esg.db` | SQLite needs nothing installed. For MySQL: `mysql+pymysql://user:pass@localhost:3306/esg` |
| `SECRET_KEY` | dev placeholder | Signs JWTs. Generate: `python -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `DEFAULT_ADMIN_USERNAME` / `_PASSWORD` | `Admin` / `12345` | Seeded once, on an empty database |
| `CORS_ORIGINS` | localhost:5173, :4173 | Comma-separated |
| `MAX_UPLOAD_MB` | `20` | |

### No language model

The backend calls no external AI service and needs no AI key:

- **Extraction** → regex patterns over the report text. Only figures
  stated in plain sentences are found, so review them and enter the rest.
- **Report drafting** → templates over the real figures.
- **Assistant** → keyword routing over the real figures.

None of these can invent a number: each works only from values already
in the database or stated in the uploaded report.

## Layout

```
backend/
├── app/
│   ├── main.py             FastAPI app, CORS, startup seeding
│   ├── config.py           settings from .env
│   ├── database.py         SQLAlchemy engine (SQLite or MySQL)
│   ├── models.py           7 tables
│   ├── schemas.py          request/response shapes
│   ├── auth.py             bcrypt + JWT
│   ├── catalogue.py        loads data_catalogue.json
│   ├── routers/            auth · companies · uploads · reports · chat · meta
│   └── services/
│       ├── calculator.py        ESG formulas
│       ├── compliance.py        BRSR + CSRD mapping
│       ├── metric_extraction.py figures out of report text
│       ├── narrative.py         report sections + assistant answers
│       ├── extract.py           PDF/XLSX/CSV → text
│       └── pdf_service.py       ReportLab
├── scripts/
│   ├── import_companies.py  load the ratings CSV
│   └── sync_catalogue.py    regenerate the shared catalogue
└── data/companies.csv
```

## The shared catalogue

`app/data_catalogue.json` is **generated** from the frontend's
TypeScript (`frontend/src/data/metrics.ts` and `frameworks.ts`). Metric
keys, units and framework definitions must match on both sides, so the
TypeScript is the single source and this extracts it:

```bash
python -m scripts.sync_catalogue
```

Do not hand-edit the JSON.

## Endpoints

| Method | Path | Does |
|---|---|---|
| `POST` | `/api/auth/signup` | Create a login, optionally linked to a company |
| `POST` | `/api/auth/login` | Returns a JWT |
| `GET` | `/api/auth/me` | Current user |
| `GET` | `/api/companies/search?q=` | Type-ahead. Empty `q` returns `[]` and touches nothing |
| `GET` | `/api/companies/resolve?name=` | Exact-ish lookup by name or ticker |
| `GET` | `/api/companies/{id}/dashboard` | Everything one screen needs, in one call |
| `GET`/`PUT` | `/api/companies/{id}/data?year=` | Activity metrics |
| `POST` | `/api/uploads` | Upload a report; extracts metrics and merges them |
| `GET` | `/api/reports?companyId=&year=&framework=` | Get or create |
| `POST` | `/api/reports/{id}/sections/{key}/generate` | Draft one section |
| `PUT` | `/api/reports/{id}/sections/{key}` | Save a human edit |
| `POST` | `/api/reports/{id}/export` | PDF |
| `POST` | `/api/assistant/chat` | Chatbot; resolves the company from the question |
| `GET` | `/api/meta/metrics` · `/frameworks` | Metric catalogue and framework definitions |

Everything except `/api/health` and the two auth entry points requires a
bearer token. A company login reaches only its own company; the admin
reaches all.

## Importing data

The bundled `data/companies.csv` is imported automatically the first
time the API starts against an empty database
(`IMPORT_COMPANIES_IF_EMPTY=true`). To refresh it or load another file:

```bash
python -m scripts.import_companies [path/to/file.csv]
```

Idempotent — re-running updates rows rather than duplicating them. Two
layouts are auto-detected:

- **graded** — `ticker,name,…,environment_score,social_score,governance_score,…`
  (the bundled `data/companies.csv`, 722 companies)
- **risk** — semicolon-delimited, with `esg`, `Controversies.*`, `sdg.*`

Percentiles are computed across the imported set at import time, which
is what makes the three pillar scores comparable — they sit on
different raw scales.

## What the ratings data is not

The imported dataset carries **scores and grades, not activity data**.
There is no electricity, fuel, water, waste or headcount in it, so no
emissions can be derived from it. Those figures come from a report
uploaded against a company, or from manual entry.

This is why a company shows a ratings view until someone uploads its
report, and the full emissions dashboard afterwards.

## Data handling

A metric that was not reported is **absent**, never `0`. An unmeasured
figure and a measured zero are different claims, and the gap detection,
the compliance coverage figure and the report drafting all depend on
the distinction. The save endpoint drops nulls rather than coercing
them.

## MySQL

```sql
CREATE DATABASE esg CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'esg'@'localhost' IDENTIFIED BY 'yourpassword';
GRANT ALL PRIVILEGES ON esg.* TO 'esg'@'localhost';
```

```ini
DATABASE_URL=mysql+pymysql://esg:yourpassword@localhost:3306/esg
```

Tables are created on startup. Re-run the import afterwards.
