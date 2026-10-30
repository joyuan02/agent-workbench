$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonPath = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw "Run: py -3.12 scripts/manage.py setup"
}
& $pythonPath -X utf8 (Join-Path $PSScriptRoot "manage.py") start
if ($LASTEXITCODE -ne 0) { throw "Workbench failed to start." }
