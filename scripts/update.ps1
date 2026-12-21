<#
.SYNOPSIS
    Update colcount on the lab PC (build plan 10.1).
.DESCRIPTION
    Double-click "Update colcount" on the desktop, or run this script from
    PowerShell. It fetches the latest code, installs the locked dependencies,
    upgrades the database and runs the self test. Every step prints a line;
    the window stays open at the end so the result can be read.

    Nothing is deleted: images, counts and settings live in the data root.
    The database is copied aside before it is migrated, and the copy is put
    back if a step fails, together with the previous commit, so the PC is
    always left on a version that works against its own database.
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
    if ($Branch -eq "HEAD") {
        throw "this checkout is not on a branch; run: git checkout main"
    }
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
    # A copy first: a rollback needs the database the old code expects.
    $dbCopy = (& uv run colcount backup-db | Select-Object -Last 1).Trim()
    if ($dbCopy -ne "") { Write-Host "   database copied to $dbCopy" }
    # Migrate in place. "reindex" would rebuild the database from the files
    # and must stay a thing you ask for, not part of every update.
    Run "uv" @("run", "colcount", "upgrade-db")

    Step "4/4 self test"
    Run "uv" @("run", "colcount", "selftest")

    Write-Host "`nUpdate finished: $before -> $after" -ForegroundColor Green
    $code = 0
}
catch {
    Write-Host "`nUpdate FAILED: $_" -ForegroundColor Red
    Write-Host "Rolling back to $before" -ForegroundColor Yellow
    # Reset the branch rather than checking the commit out, so the checkout
    # stays on a branch and the next update knows where it is.
    & git reset --hard $before
    & uv sync --frozen
    if ($dbCopy -ne "" -and $dbCopy -ne $null -and (Test-Path $dbCopy)) {
        $db = $dbCopy -replace "\.pre-update$", ""
        Copy-Item -Force $dbCopy $db
        Write-Host "   database restored from $dbCopy"
    }
    & uv run colcount selftest
    Write-Host "`nThe previous version is back. Send the lines above to the maintainer." -ForegroundColor Yellow
    $code = 1
}

if (-not $NoPause) { Write-Host "`nPress any key to close"; $null = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown") }
exit $code
