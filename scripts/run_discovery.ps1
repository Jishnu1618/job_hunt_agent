param(
    [string]$SourcesPath = "config\sources.yaml",
    [string]$ExportPath = "data\ranked_latest.json"
)

$ErrorActionPreference = "Stop"

Write-Host "Running M3 multi-source discovery and M4 high-fit ranking..."
uv run python -m app.cli discover --all --sources $SourcesPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
uv run python -m app.cli rank --high-fit --export $ExportPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
uv run python -m app.cli health
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
