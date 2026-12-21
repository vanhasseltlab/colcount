<#
.SYNOPSIS
    Put "colcount" and "Update colcount" shortcuts on the desktop (build plan 10.2).
.DESCRIPTION
    Run once per PC, from PowerShell in the repository:

        powershell -ExecutionPolicy Bypass -File scripts\install_shortcut.ps1

    It makes two shortcuts in the current user's Desktop folder: one starts
    the app full screen through scripts\colcount.cmd, the other runs
    scripts\update.ps1. Running it again overwrites them, which is how you
    repair a shortcut that points at an old folder.
.PARAMETER Desktop
    Where to put the shortcuts. Default: the current user's desktop.
#>
[CmdletBinding()]
param(
    [string]$Desktop = [Environment]::GetFolderPath("Desktop")
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell

function New-Shortcut([string]$name, [string]$target, [string]$arguments, [string]$description) {
    $path = Join-Path $Desktop "$name.lnk"
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $target
    $link.Arguments = $arguments
    $link.WorkingDirectory = $repo
    $link.Description = $description
    $icon = Join-Path $repo "scripts\colcount.ico"
    if (Test-Path $icon) { $link.IconLocation = "$icon,0" }
    $link.Save()
    Write-Host "wrote $path"
}

New-Shortcut "colcount" (Join-Path $repo "scripts\colcount.cmd") "" "Start the CFU counter in full screen"
New-Shortcut "Update colcount" "powershell.exe" `
    "-ExecutionPolicy Bypass -File `"$repo\scripts\update.ps1`"" `
    "Fetch the latest colcount, install it and run the self test"

Write-Host "`nDone. Both shortcuts are on the desktop." -ForegroundColor Green
