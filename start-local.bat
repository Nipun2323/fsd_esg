@echo off
rem ---------------------------------------------------------------------
rem  Verdant ESG - run the whole app on this PC. Double-click this file.
rem
rem  It sets everything up on the first run, clears out any old copy of
rem  the app still running in the background, starts the backend and the
rem  website in two windows, and opens http://localhost:5173.
rem
rem  To stop the app: close the two windows it opens.
rem ---------------------------------------------------------------------
setlocal
title Verdant ESG - starting
cd /d "%~dp0"

where python >nul 2>nul || (
  echo Python is not installed, or not on PATH.
  echo Install Python 3.11+ from python.org and tick "Add python.exe to PATH".
  goto :fail
)
where npm.cmd >nul 2>nul || (
  echo Node.js is not installed. Install Node.js 20+ from nodejs.org.
  goto :fail
)

echo.
echo [1/5] Stopping any old copy of the app still running...
powershell -NoProfile -Command "foreach ($port in 8000,8001,8010,8765,5173) { Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $p = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue; if ($p -and ($p.ProcessName -like 'python*' -or $p.ProcessName -like 'uvicorn*' -or $p.ProcessName -eq 'node')) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue } } }"

echo [2/5] Preparing the backend (the first run takes a minute or two)...
cd backend
if not exist .venv\Scripts\python.exe (
  python -m venv .venv || goto :fail
)
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt || goto :fail
if not exist .env (
  .venv\Scripts\python -c "import secrets, pathlib; t = pathlib.Path('.env.example').read_text(); pathlib.Path('.env').write_text(t.replace('SECRET_KEY=\n', 'SECRET_KEY=' + secrets.token_urlsafe(48) + '\n'))" || goto :fail
  echo       Created backend\.env with a new secret key.
)

rem Port 8000 unless Windows or another program has taken it.
set PORT=
for %%p in (8000 8001 8010 8765) do (
  if not defined PORT (
    .venv\Scripts\python -c "import socket; socket.socket().bind(('127.0.0.1', %%p))" 2>nul && set PORT=%%p
  )
)
if not defined PORT (
  echo No free port for the backend - 8000, 8001, 8010 and 8765 are all in use.
  goto :fail
)

echo [3/5] Starting the backend on port %PORT%...
start "Verdant ESG - backend (keep this window open)" cmd /k ".venv\Scripts\python -m uvicorn app.main:app --port %PORT%"

echo [4/5] Preparing the website...
cd ..\frontend
rem Tell the website which port the backend is on.
> .env.local echo VITE_API_BASE_URL=http://localhost:%PORT%
call npm.cmd install --no-audit --no-fund --loglevel=error || goto :fail
start "Verdant ESG - website (keep this window open)" cmd /k "npm.cmd run dev -- --host localhost --port 5173 --strictPort"

echo [5/5] Waiting for the backend to answer (the first start imports 722 companies)...
powershell -NoProfile -Command "for ($i = 0; $i -lt 90; $i++) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:%PORT%/api/health | Out-Null; exit 0 } catch { Start-Sleep -Seconds 1 } }; exit 1"
if errorlevel 1 (
  echo.
  echo The backend did not start. Look at the "Verdant ESG - backend" window for the error.
  goto :fail
)

start "" http://localhost:5173
echo.
echo  Verdant ESG is running:  http://localhost:5173
echo  Sign in as Admin / 12345 (unless you changed it in backend\.env).
echo  To stop it, close the two "Verdant ESG" windows.
echo.
timeout /t 8 >nul
exit /b 0

:fail
echo.
echo Setup stopped. Send a screenshot of this window if you need help.
pause
exit /b 1
