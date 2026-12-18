param(
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

Write-Host "Starting local-only HITL Job Engine dashboard on http://127.0.0.1:$Port"
uv run uvicorn app.api:app --host 127.0.0.1 --port $Port
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
