# Windows (PowerShell): makes `premanterminal-performancetest` available from anywhere.
# Run:  powershell -ExecutionPolicy Bypass -File .\install.ps1
$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$script  = Join-Path $project "premanterminal-performancetest.py"
$binDir  = Join-Path $env:USERPROFILE ".ptperf\bin"

if (-not (Get-Command py -ErrorAction SilentlyContinue) -and -not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3 not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH')."
}
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$shim = "@echo off`r`nwhere py >nul 2>nul`r`nif %ERRORLEVEL%==0 (py -3 `"$script`" %*) else (python `"$script`" %*)`r`nexit /b %ERRORLEVEL%`r`n"
Set-Content -Path (Join-Path $binDir "premanterminal-performancetest.cmd") -Value $shim -Encoding ASCII

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";") -notcontains $binDir) {
    [Environment]::SetEnvironmentVariable("Path", ($userPath.TrimEnd(";") + ";" + $binDir), "User")
    Write-Host "Added $binDir to your user PATH. Open a NEW terminal window."
} else {
    Write-Host "$binDir is already in PATH."
}
if (-not (Get-Command k6 -ErrorAction SilentlyContinue)) { Write-Host "NOTE: k6 not installed yet: winget install k6 --source winget" }
Write-Host "Test it:  premanterminal-performancetest --help"
