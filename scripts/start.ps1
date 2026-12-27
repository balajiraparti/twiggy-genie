<#
Starts Twiggy Genie on this computer and opens it in the browser.

  .\scripts\start.ps1           start the app at http://localhost:8000
  .\scripts\start.ps1 -Setup    first run: also create and fill the database tables
  .\scripts\start.ps1 -Check    only test the model keys, with one small request each

It needs .env with DATABASE_URL (or SUPABASE_CONNECTION_URI) and at least one of GROQ_API_KEY,
GEMINI_API_KEY or OPENROUTER_API_KEY. Genie and demo accounts are switched on for this run
only, so nothing in .env changes. Press Ctrl+C to stop.
#>
param([switch]$Setup, [switch]$Check, [int]$Port = 8000)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

function Invoke-Step([string]$What, [scriptblock]$Command) {
    Write-Host "$What..." -ForegroundColor Green
    & $Command
    if ($LASTEXITCODE) { throw "$What failed. The message above says why." }
}

# backend\.venv first: a root .venv may belong to the notebook project and lack these packages.
$python = @("backend\.venv\Scripts\python.exe", ".venv\Scripts\python.exe", ".venv/bin/python") |
    Where-Object { Test-Path $_ } | Select-Object -First 1 | ForEach-Object { (Resolve-Path $_).Path }
if (-not $python) {
    Invoke-Step "Creating the Python environment" { python -m venv .venv }
    $python = (Resolve-Path ".venv\Scripts\python.exe").Path
}
if (-not (Test-Path ".env")) { throw "Copy .env.example to .env and fill in the database and model keys first." }

# This run only. A value set here wins over .env.
$env:ENABLE_GENIE = "true"
$env:ENABLE_EVAL_TOKENS = "true"

$modules = "fastapi psycopg_pool mcp langgraph guardrails_ai presidio_analyzer en_core_web_sm sentence_transformers faster_whisper"
& $python -c "import importlib.util, sys; sys.exit(any(importlib.util.find_spec(m) is None for m in sys.argv[1].split()))" $modules
if ($LASTEXITCODE) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        Invoke-Step "Installing Python packages" { uv pip install --python $python -r backend/requirements.txt }
    } else {
        Invoke-Step "Installing Python packages" { & $python -m pip install -r backend/requirements.txt }
    }
}

if ($Check) {
    Invoke-Step "Testing the model keys" { & $python -m backend.genie.providers }
    return
}
if ($Setup) {
    Invoke-Step "Creating the database tables" { & $python -m backend.db init }
    Invoke-Step "Loading the restaurants and dishes" { & $python -m backend.db seed }
}

Push-Location web
try {
    if (-not (Test-Path "node_modules")) { Invoke-Step "Installing web packages" { npm ci } }
    Invoke-Step "Building the web app" { npm run build --silent -- --logLevel error }
} finally { Pop-Location }

$url = "http://localhost:$Port"
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is already in use. Stop that program, or run with -Port 8001."
}
$server = Start-Process -FilePath $python -NoNewWindow -PassThru -ArgumentList `
    "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", $Port
try {
    $ready = $false
    foreach ($i in 1..120) {
        if ($server.HasExited) { throw "The server stopped. The message above says why." }
        try {
            Invoke-WebRequest "http://127.0.0.1:$Port/readyz" -UseBasicParsing -TimeoutSec 15 | Out-Null
            $ready = $true
            break
        } catch { Start-Sleep -Seconds 1 }
    }
    if ($ready) {
        Write-Host "Genie is ready at $url" -ForegroundColor Green
        Start-Process "$url/#login"
    } else {
        Write-Host "The server runs, but the database is not ready. Check DATABASE_URL in .env, then run .\scripts\start.ps1 -Setup" -ForegroundColor Yellow
    }
    Wait-Process -Id $server.Id
} finally {
    if (-not $server.HasExited) { Stop-Process -Id $server.Id }
}
