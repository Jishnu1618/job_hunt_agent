$ErrorActionPreference = "Stop"

Write-Host "1. Installing Python dependencies with uv..."
uv sync --locked
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "2. Initializing local SQLite schema..."
uv run python -m app.cli init
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

if (Get-Command npm -ErrorAction SilentlyContinue) {
    Write-Host "3. Building local React dashboard..."
    Push-Location frontend
    try {
        npm ci
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        npm run build
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
} else {
    Write-Host "3. Skipping frontend build (npm not found on PATH)."
}

Write-Host "4. Verifying system health..."
uv run python -m app.cli health
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
