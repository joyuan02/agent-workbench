$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonPath = Join-Path $projectRoot ".venv\Scripts\python.exe"
& $pythonPath -X utf8 (Join-Path $PSScriptRoot "manage.py") stop
if ($LASTEXITCODE -ne 0) { throw "Workbench failed to stop." }
