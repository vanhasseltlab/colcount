<#
.SYNOPSIS
    Update colcount on the lab PC (build plan 10.1).
.DESCRIPTION
    Double-click "Update colcount" on the desktop, or run this script from
    PowerShell. It fetches the latest code, installs the locked dependencies,
    upgrades the database and runs the self test. Every step prints a line;
    the window stays open at the end so the result can be read.

    Nothing is deleted: images, counts and settings live in the data root,
    which this script never touches. If a step fails, the previous version is
    restored with "git checkout" of the recorded commit and the self test is
    run again, so the PC is always left on a version that works.
.PARAMETER Branch
    Branch to update to. Default: the branch the checkout is on.
.PARAMETER NoPause
    Do not wait for a key press at the end (for unattended runs).
#>
[CmdletBinding()]
param(
    [string]$Branch = "",
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function Step([string]$name) { Write-Host "`n== $name" -ForegroundColor Cyan }
function Run([string]$exe, [string[]]$argv) {
    Write-Host "   $exe $($argv -join ' ')"
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { throw "$exe $($argv -join ' ') failed with exit code $LASTEXITCODE" }
}

$before = (& git rev-parse HEAD).Trim()
Write-Host "colcount update" -ForegroundColor Green
Write-Host "repository $repo"
Write-Host "current    $before"

try {
    Step "1/4 fetching the latest code"
    if ($Branch -eq "") { $Branch = (& git rev-parse --abbrev-ref HEAD).Trim() }
    $dirty = (& git status --porcelain)
    if ($dirty) {
        throw "there are local changes in $repo; commit or discard them before updating:`n$dirty"
    }
    Run "git" @("fetch", "--tags", "origin")
    Run "git" @("checkout", $Branch)
    Run "git" @("merge", "--ff-only", "origin/$Branch")
    $after = (& git rev-parse HEAD).Trim()
    if ($after -eq $before) { Write-Host "   already up to date" }

    Step "2/4 installing dependencies"
    Run "uv" @("sync", "--frozen")

    Step "3/4 upgrading the database"
    Run "uv" @("run", "colcount", "reindex")

    Step "4/4 self test"
    Run "uv" @("run", "colcount", "selftest")

    Write-Host "`nUpdate finished: $before -> $after" -ForegroundColor Green
    $code = 0
}
catch {
    Write-Host "`nUpdate FAILED: $_" -ForegroundColor Red
    Write-Host "Rolling back to $before" -ForegroundColor Yellow
    & git checkout --force $before
    & uv sync --frozen
    & uv run colcount selftest
    Write-Host "`nThe previous version is back. Send the lines above to the maintainer." -ForegroundColor Yellow
    $code = 1
}

if (-not $NoPause) { Write-Host "`nPress any key to close"; $null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown") }
exit $code
