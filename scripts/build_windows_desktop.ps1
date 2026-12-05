#Requires -Version 5.1
param(
    [string]$Python = 'python',
    [string]$PythonArchive,
    [string]$Wheelhouse
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$desktop = Join-Path $repo 'desktop'
$frontend = Join-Path $repo 'frontend'
$packager = Join-Path $PSScriptRoot 'build_desktop_runtime.py'

function Invoke-BuildStep {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with code $LASTEXITCODE"
    }
}

if ($PythonArchive) { $PythonArchive = (Resolve-Path -LiteralPath $PythonArchive).Path }
if ($Wheelhouse) { $Wheelhouse = (Resolve-Path -LiteralPath $Wheelhouse).Path }
if (Test-Path -LiteralPath $Python -PathType Leaf) { $Python = (Resolve-Path -LiteralPath $Python).Path }

Push-Location $frontend
try {
    Invoke-BuildStep 'npm.cmd' @('ci')
    Invoke-BuildStep 'npm.cmd' @('run', 'build')
} finally {
    Pop-Location
}

Push-Location $repo
try {
    $runtimeArgs = @('-X', 'utf8', $packager, '--replace')
    if ($PythonArchive) { $runtimeArgs += @('--python-archive', $PythonArchive) }
    if ($Wheelhouse) { $runtimeArgs += @('--wheelhouse', $Wheelhouse) }
    Invoke-BuildStep $Python $runtimeArgs
} finally {
    Pop-Location
}

Push-Location $desktop
try {
    Invoke-BuildStep 'npx.cmd' @('--yes', '@tauri-apps/cli@2.13.0', 'build', '--ci', '--bundles', 'nsis', '--target', 'x86_64-pc-windows-msvc', '--', '--locked')
} finally {
    Pop-Location
}
