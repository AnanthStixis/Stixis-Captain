<#
.SYNOPSIS
  Install (or remove) the Captain desktop agent as a scheduled task for the signed-in user.

.DESCRIPTION
  Copies the agent to %LOCALAPPDATA%\Stixis\CaptainAgent and registers a task that runs it
  at logon and every day at 12:00, as the user (MCP configs and app installs are per user).
  Intune: deploy as a user-context PowerShell script, or wrap in a Win32 app with this as
  the install command and `-Uninstall` as the uninstall command.

  A package downloaded from Connect Your Tools needs no key: double-click
  Install-CaptainDesktopAgent.cmd. The package's install code (captain.json) only lets the agent
  ASK to connect; the person approves in the console and receives their own key.

.EXAMPLE
  .\Register-CaptainDesktopAgent.ps1 -CaptainUrl https://captain.corp.example -KeyFile \\share\captain\desktop-fleet.key
.EXAMPLE
  .\Register-CaptainDesktopAgent.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$CaptainUrl,
    [string]$KeyFile,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"
$TaskName = "Stixis Captain desktop agent"
$Dir = Join-Path $env:LOCALAPPDATA "Stixis\CaptainAgent"

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    if (Test-Path $Dir) { Remove-Item -Recurse -Force $Dir }
    Write-Output "removed"
    exit 0
}
# A package downloaded from the Captain dashboard carries captain.json with the address.
$preset = Join-Path $PSScriptRoot "captain.json"
$installToken = $null
$allowHttp = $false
if (Test-Path $preset) {
    $pj = Get-Content -LiteralPath $preset -Raw | ConvertFrom-Json
    if (-not $CaptainUrl) { $CaptainUrl = $pj.captainUrl }
    if (-not $KeyFile) {
        $installToken = [string]$pj.installToken
        $allowHttp = ($pj.allowInsecureHttp -eq $true)
    }
}
if (-not $CaptainUrl -or (-not $KeyFile -and -not $installToken)) {
    throw "Pass -CaptainUrl and -KeyFile, or use the package from Connect Your Tools (it carries its own install code), or -Uninstall."
}
$u = [Uri]$CaptainUrl.TrimEnd("/")
if ($u.Scheme -ne "https" -and -not $allowHttp -and $u.Host -notin @("127.0.0.1", "localhost", "::1")) {
    throw "Captain's address must use https."
}

New-Item -ItemType Directory -Force $Dir | Out-Null
Copy-Item (Join-Path $PSScriptRoot "Invoke-CaptainDesktopAgent.ps1") $Dir -Force
Copy-Item (Join-Path $PSScriptRoot "Captain-Provisioning.ps1") $Dir -Force
New-Item -ItemType Directory -Force (Join-Path $Dir "apps") | Out-Null
Copy-Item (Join-Path $PSScriptRoot "apps\*.ps1") (Join-Path $Dir "apps") -Force
New-Item -ItemType Directory -Force (Join-Path $Dir "claude") | Out-Null
Copy-Item (Join-Path $PSScriptRoot "claude\*.ps1") (Join-Path $Dir "claude") -Force
$agent = Join-Path $Dir "Invoke-CaptainDesktopAgent.ps1"
if ($KeyFile) {
    # The fleet key is stored for this user only (it can only send desktop reports).
    $keyPath = Join-Path $Dir "fleet.key"
    Copy-Item -LiteralPath $KeyFile $keyPath -Force
    icacls $keyPath /inheritance:r /grant:r "$($env:USERNAME):(R)" | Out-Null
    $agentArgs = "-CaptainUrl `"$CaptainUrl`" -KeyFile `"$keyPath`""
} else {
    # The install code is stored for this user only. It cannot read or report anything: it only
    # lets the agent start an enrollment that this person must approve.
    $tokenPath = Join-Path $Dir "install.token"
    [IO.File]::WriteAllText($tokenPath, $installToken, (New-Object Text.UTF8Encoding($false)))
    icacls $tokenPath /inheritance:r /grant:r "$($env:USERNAME):(R)" | Out-Null
    $agentArgs = "-CaptainUrl `"$CaptainUrl`" -InstallTokenFile `"$tokenPath`""
    if ($allowHttp) { $agentArgs += " -AllowInsecureHttp" }
}
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$agent`" $agentArgs"
$triggers = @(
    (New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"),
    (New-ScheduledTaskTrigger -Daily -At "12:00")
)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Description "Reports AI desktop apps and MCP bypasses to Stixis Captain (metadata only)." -Force | Out-Null
Write-Output "installed: '$TaskName' runs at logon and daily at 12:00"
if (-not $KeyFile) {
    # Connect the person's apps now instead of at the next logon (a browser page opens to approve).
    Start-ScheduledTask -TaskName $TaskName
    Write-Output "started: approve the code in the page that opens; Codex and Claude Desktop are then set up"
}
