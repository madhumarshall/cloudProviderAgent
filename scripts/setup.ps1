# CloudForge one-shot installer for PowerShell.
# Usage: .\scripts\setup.ps1 [-Keyring] [-NoWizard] [-NoTests]
# If scripts are blocked: powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
param([switch]$Keyring, [switch]$NoWizard, [switch]$NoTests)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path .venv)) {
    Write-Host "==> Creating .venv"
    $sysPy = $null
    foreach ($c in @(@("py", "-3"), @("python"), @("python3"))) {
        $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $extra = @($c | Select-Object -Skip 1)
        & $cmd.Source @extra -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { $sysPy = @($cmd.Source) + $extra; break }
    }
    if (-not $sysPy) { throw "Python 3.11+ not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH'), then rerun." }
    $sysExtra = @($sysPy | Select-Object -Skip 1)
    & $sysPy[0] @sysExtra -m venv .venv
}
$py = Join-Path $root ".venv\Scripts\python.exe"
$extras = if ($Keyring) { "dev,keyring" } else { "dev" }
Write-Host "==> Installing CloudForge"
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet -e ".[$extras]"
if (-not $NoTests) { Write-Host "==> Running tests (mocked, free)"; & $py -m pytest -q }
Write-Host "==> Diagnostics"; & $py -m cloudforge.cli doctor
Write-Host "`nDone. Run from any folder:  & '$root\.venv\Scripts\cloudforge.exe' run `"Summarize this project`""
if (-not $NoWizard) {
    $a = Read-Host "Run 'cloudforge setup' now to enter your OpenAI key (masked)? [Y/n]"
    if ($a -eq "" -or $a -match "^[Yy]") { & $py -m cloudforge.cli setup }
}
