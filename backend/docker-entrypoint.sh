#!/bin/sh
set -e

# The API imports the bundled company dataset itself when its database
# has no companies (IMPORT_COMPANIES_IF_EMPTY, on by default).

# PORT is injected by Cloud Run and App Runner; the Dockerfile defaults it.
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips='*'
