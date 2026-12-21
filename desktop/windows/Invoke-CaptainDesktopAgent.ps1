<#
.SYNOPSIS
  Captain desktop agent v1 (ADR-006): report AI desktop apps and MCP bypasses. Observe-only.

.DESCRIPTION
  Runs as the signed-in user (Intune / scheduled task, once a day). Sends ONE report to
  Captain's gateway (POST /v1/desktop/report):
    - which of ChatGPT, Claude, Cursor and VS Code are installed or running, with version;
    - which MCP servers Claude Desktop, Cursor and VS Code are configured to use: only each
      server's NAME, whether it is a local program (stdio) or remote (http), and the remote
      HOST name.
  It never reads or sends prompts, files, file paths, command arguments, environment
  variables, headers, tokens or the machine name. The device is a SHA-256 of the Windows
  machine id. It never blocks anything and changes nothing on the machine.

  Use -DryRun to print exactly what would be sent, without sending it.

.PARAMETER CaptainUrl
  The gateway, e.g. https://captain.corp.example. Plain http is refused except for this machine.

.PARAMETER KeyFile
  File holding the fleet's Captain key (a key whose principal has the desktop-agent role and
  whose system allows no models). Alternatively set CAPTAIN_DESKTOP_KEY in the environment.

.EXAMPLE
  .\Invoke-CaptainDesktopAgent.ps1 -CaptainUrl https://captain.corp.example -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$CaptainUrl,
    [string]$KeyFile,
    # Package install code (from captain.json, stored by the installer). Replaces the fleet key.
    [string]$InstallTokenFile,
    # Closed QA network only: allow plain http. Set by the installer from captain.json.
    [switch]$AllowInsecureHttp,
    [switch]$DryRun,
    # Connect supported AI apps to Captain (sign-in once, then automatic). Default: on. Use
    # -NoProvision for a report-only agent (the previous behaviour).
    [switch]$NoProvision,
    # Which apps to connect on this run. Default: all supported apps. Use it for a staged rollout,
    # e.g. -ProvisionApps claude to leave Codex exactly as it is.
    [ValidateSet("codex", "claude")][string[]]$ProvisionApps = @("codex", "claude")
)
$ErrorActionPreference = "Stop"
$AgentVersion = "1.3.0"
. (Join-Path $PSScriptRoot "Captain-Provisioning.ps1")
if ($AllowInsecureHttp) { $script:AllowInsecureHttp = $true }
if ($InstallTokenFile -and (Test-Path -LiteralPath $InstallTokenFile)) {
    $script:InstallToken = (Get-Content -LiteralPath $InstallTokenFile -Raw).Trim()
}
. (Join-Path $PSScriptRoot "apps\codex.ps1")
. (Join-Path $PSScriptRoot "apps\claude.ps1")

function Get-DeviceId {
    $guid = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Cryptography" -Name MachineGuid).MachineGuid
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $hash = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes("captain-device|$guid"))
    return (($hash | ForEach-Object { $_.ToString("x2") }) -join "").Substring(0, 32)
}

function Get-UserId {
    try {
        $upn = (& whoami.exe /upn 2>$null)
        if ($LASTEXITCODE -eq 0 -and $upn -match "@") { return $upn.Trim() }
    } catch { }
    return "$env:USERDOMAIN\$env:USERNAME"
}

function Get-CleanVersion([string]$v) {
    if (-not $v) { return $null }
    $clean = ($v -replace "[^0-9A-Za-z.\-+]", "")
    if ($clean.Length -gt 40) { $clean = $clean.Substring(0, 40) }
    if ($clean) { return $clean } else { return $null }
}

function Get-ExeVersion([string[]]$paths) {
    foreach ($p in $paths) {
        if ($p -and (Test-Path -LiteralPath $p)) {
            return @{ found = $true; version = (Get-CleanVersion (Get-Item -LiteralPath $p).VersionInfo.ProductVersion) }
        }
    }
    return @{ found = $false; version = $null }
}

function Get-AppxVersion([string]$namePattern) {
    try {
        $pkg = Get-AppxPackage -Name $namePattern -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($pkg) { return @{ found = $true; version = (Get-CleanVersion ([string]$pkg.Version)) } }
    } catch { }
    return @{ found = $false; version = $null }
}

# App -> how to find it. Install locations are the vendors' defaults (per-user installers
# and the Microsoft Store); they are not verified for every version.
$Apps = @(
    @{ app = "chatgpt"; processes = @("ChatGPT"); appx = "OpenAI.ChatGPT*";
       exes = @("$env:LOCALAPPDATA\Programs\ChatGPT\ChatGPT.exe") },
    @{ app = "claude"; processes = @("claude"); appx = "*Claude*";
       exes = @("$env:LOCALAPPDATA\AnthropicClaude\claude.exe", "$env:LOCALAPPDATA\Programs\claude\Claude.exe") },
    @{ app = "cursor"; processes = @("Cursor"); appx = $null;
       exes = @("$env:LOCALAPPDATA\Programs\cursor\Cursor.exe") },
    @{ app = "vscode"; processes = @("Code"); appx = $null;
       exes = @("$env:LOCALAPPDATA\Programs\Microsoft VS Code\Code.exe", "$env:ProgramFiles\Microsoft VS Code\Code.exe") }
)

function Get-AppsSeen {
    $out = @()
    foreach ($a in $Apps) {
        $exe = Get-ExeVersion $a.exes
        $store = if ($a.appx) { Get-AppxVersion $a.appx } else { @{ found = $false; version = $null } }
        $procs = @(Get-Process -Name $a.processes -ErrorAction SilentlyContinue)
        $running = $procs.Count -gt 0
        $version = if ($exe.version) { $exe.version } else { $store.version }
        $fromProcess = $false
        if ($running -and -not $version) {
            # Installed somewhere we did not look: the running process proves it. Only its
            # version is read; its path is never sent.
            $p = $procs | Where-Object { $_.Path } | Select-Object -First 1
            if ($p) { $version = Get-CleanVersion (Get-Item -LiteralPath $p.Path).VersionInfo.ProductVersion; $fromProcess = $true }
        }
        $out += [ordered]@{
            app       = $a.app
            installed = [bool]($exe.found -or $store.found -or $fromProcess)
            running   = $running
            version   = $version
        }
    }
    return $out
}

# MCP configuration files, per app. Only names, transport and remote host are read out.
$McpFiles = @(
    @{ app = "claude"; path = "$env:APPDATA\Claude\claude_desktop_config.json" },
    @{ app = "cursor"; path = "$env:USERPROFILE\.cursor\mcp.json" },
    @{ app = "vscode"; path = "$env:APPDATA\Code\User\mcp.json" }
)
Get-ChildItem -Path "$env:APPDATA\Code\User\profiles" -Directory -ErrorAction SilentlyContinue |
    ForEach-Object { $McpFiles += @{ app = "vscode"; path = (Join-Path $_.FullName "mcp.json") } }

function Get-McpServersSeen {
    $out = @()
    foreach ($f in $McpFiles) {
        if (-not (Test-Path -LiteralPath $f.path)) { continue }
        try { $doc = Get-Content -LiteralPath $f.path -Raw -Encoding UTF8 | ConvertFrom-Json } catch { continue }
        $section = $null
        foreach ($key in @("mcpServers", "servers")) {
            if ($doc.PSObject.Properties.Name -contains $key) { $section = $doc.$key; break }
        }
        if (-not $section) { continue }
        foreach ($prop in $section.PSObject.Properties) {
            $cfg = $prop.Value
            $name = [string]$prop.Name
            if ($name.Length -gt 80) { $name = $name.Substring(0, 80) }
            $url = $null
            if ($cfg.PSObject.Properties.Name -contains "url") { $url = [string]$cfg.url }
            if ($url) {
                $remoteHost = $null
                try { $remoteHost = ([Uri]$url).Host.ToLowerInvariant() } catch { $remoteHost = "unparseable" }
                if (-not $remoteHost) { $remoteHost = "unparseable" }
                $out += [ordered]@{ app = $f.app; server = $name; transport = "http"; remote_host = $remoteHost }
            } elseif ($cfg.PSObject.Properties.Name -contains "command") {
                # A local program: never governable by a proxy. Its command line is NOT read.
                $out += [ordered]@{ app = $f.app; server = $name; transport = "stdio"; remote_host = $null }
            }
        }
    }
    return $out
}

# Codex: is Captain's hook really in force? Yes/no facts only. The requirements file is read
# for a few fixed phrases and none of its text is sent.
function Get-CodexHookState {
    $installed = $false
    try { $installed = [bool](Get-AppxPackage -Name "*Codex*" -ErrorAction SilentlyContinue | Select-Object -First 1) } catch { }
    if (-not $installed) { $installed = @(Get-Process -Name "Codex" -ErrorAction SilentlyContinue).Count -gt 0 }
    if (-not $installed -and -not (Test-Path -LiteralPath "$env:USERPROFILE\.codex")) { return $null }
    $installed = $true
    $script = Join-Path $env:ProgramData "Captain\hooks\Captain-CodexHook.ps1"
    $req = Join-Path $env:ProgramData "OpenAI\Codex\requirements.toml"
    $pinned = $false; $only = $false; $declared = $false
    if (Test-Path -LiteralPath $req) {
        $t = Get-Content -LiteralPath $req -Raw -Encoding UTF8
        $pinned = [bool]($t -match "(?ms)^\s*\[features\].*?^\s*hooks\s*=\s*true")
        $only = [bool]($t -match "(?m)^\s*allow_managed_hooks_only\s*=\s*true")
        $declared = [bool]($t -match "(?s)hooks\.UserPromptSubmit.*Captain-CodexHook\.ps1")
    }
    return [ordered]@{
        installed             = $installed
        script_present        = [bool](Test-Path -LiteralPath $script)
        hooks_pinned          = $pinned
        managed_only          = $only
        captain_hook_declared = $declared
    }
}

# Provisioning: connect Codex Desktop to the gateway when it is present. Never fatal: a failure
# is reported, the daily report still goes out.
function Invoke-Provisioning([string]$fleetKey) {
    $r = [ordered]@{ app = "codex"; detected = $false; provisioned = $false; repaired = $false; enrolled = $false }
    if ($NoProvision -or ("codex" -notin $ProvisionApps) -or -not (Get-CodexDetect)) { return $null }
    $r.detected = $true
    try {
        if (-not (Get-PersonalKey)) {
            # Ask the person at most once every 4 hours, so a person who is busy is not nagged.
            $st = Get-AgentState
            $last = $null
            if ($st.PSObject.Properties.Name -contains "last_enroll_prompt") { $last = [datetime]$st.last_enroll_prompt }
            if (-not $last -or ((Get-Date) - $last).TotalHours -ge 4) {
                $st | Add-Member -NotePropertyName last_enroll_prompt -NotePropertyValue (Get-Date).ToString("o") -Force
                Save-AgentState $st
                $r.enrolled = Invoke-Enrollment -GatewayUrl $CaptainUrl -FleetKey $fleetKey -App "codex"
            }
        }
        if (Get-PersonalKey) {
            $r.repaired = [bool](Repair-Codex -GatewayUrl $CaptainUrl)
            if (-not $r.repaired) { Set-CodexProvision -GatewayUrl $CaptainUrl }
            $r.provisioned = $true
        }
    } catch { $r.error = ($_.Exception.Message -replace "[^\x20-\x7E]", "?"); if ($r.error.Length -gt 120) { $r.error = $r.error.Substring(0, 120) } }
    $h = Get-CodexHealth -GatewayUrl $CaptainUrl
    $r.health = $h
    return $r
}

# Provisioning: put Captain's prompt-check hook into Claude Desktop's Code-tab settings when
# Claude Desktop is present. The SAME personal key as Codex is reused: a person who already
# approved once for another app is not asked again. Never fatal.
function Invoke-ClaudeProvisioning([string]$fleetKey) {
    $r = [ordered]@{ detected = $false; provisioned = $false; repaired = $false; enrolled = $false }
    if ($NoProvision -or ("claude" -notin $ProvisionApps) -or -not (Get-ClaudeDetect)) { return $null }
    $r.detected = $true
    try {
        if (-not (Get-PersonalKey)) {
            $st = Get-AgentState
            $last = $null
            if ($st.PSObject.Properties.Name -contains "last_enroll_prompt") { $last = [datetime]$st.last_enroll_prompt }
            if (-not $last -or ((Get-Date) - $last).TotalHours -ge 4) {
                $st | Add-Member -NotePropertyName last_enroll_prompt -NotePropertyValue (Get-Date).ToString("o") -Force
                Save-AgentState $st
                $r.enrolled = Invoke-Enrollment -GatewayUrl $CaptainUrl -FleetKey $fleetKey -App "claude"
            }
        }
        if (Get-PersonalKey) {
            $r.repaired = [bool](Repair-Claude -GatewayUrl $CaptainUrl)
            if (-not $r.repaired) { Set-ClaudeProvision -GatewayUrl $CaptainUrl }
            $r.provisioned = $true
        }
    } catch { $r.error = ($_.Exception.Message -replace "[^\x20-\x7E]", "?"); if ($r.error.Length -gt 120) { $r.error = $r.error.Substring(0, 120) } }
    $r.health = Get-ClaudeHealth -GatewayUrl $CaptainUrl
    return $r
}

$report = [ordered]@{
    agent_version = $AgentVersion
    device        = Get-DeviceId
    user          = Get-UserId
    day           = (Get-Date).ToUniversalTime().ToString("yyyy-MM-dd")
    os            = "windows"
    apps          = @(Get-AppsSeen)
    mcp_servers   = @(Get-McpServersSeen)
}
$codex = Get-CodexHookState
if ($codex) { $report["codex"] = $codex }
$json = $report | ConvertTo-Json -Depth 5

if ($DryRun) {
    Write-Output "DRY RUN: this is exactly what would be sent to $CaptainUrl/v1/desktop/report"
    Write-Output $json
    exit 0
}

$uri = [Uri]("$($CaptainUrl.TrimEnd('/'))/v1/desktop/report")
if ($uri.Scheme -ne "https" -and -not $script:AllowInsecureHttp -and $uri.Host -notin @("127.0.0.1", "localhost", "::1")) {
    throw "Refusing to send the key over plain http to $($uri.Host). Use https."
}
# Fleet key (existing deployments) or, when the package carries an install code instead, none:
# this person's own key (made by enrollment below) reports for this computer.
$key = $env:CAPTAIN_DESKTOP_KEY
if (-not $key -and $KeyFile) { $key = (Get-Content -LiteralPath $KeyFile -Raw).Trim() }
if (-not $key -and -not $script:InstallToken) { throw "No key: pass -KeyFile or set CAPTAIN_DESKTOP_KEY." }

$prov = Invoke-Provisioning $key
if ($prov) {
    $report["provisioning"] = [ordered]@{
        detected      = [bool]$prov.detected
        enrolled      = [bool]$prov.enrolled
        provisioned   = [bool]$prov.provisioned
        repaired      = [bool]$prov.repaired
        config_routed = [bool]$prov.health.config_routed
        key_present   = [bool]$prov.health.key_present
        gateway_ok    = [bool]$prov.health.gateway_ok
    }
    if ($prov.error) { $report["provisioning"]["error"] = [string]$prov.error }
    $json = $report | ConvertTo-Json -Depth 5
}
$claude = Invoke-ClaudeProvisioning $key
if ($claude) {
    $report["claude_provisioning"] = [ordered]@{
        detected        = [bool]$claude.detected
        enrolled        = [bool]$claude.enrolled
        provisioned     = [bool]$claude.provisioned
        repaired        = [bool]$claude.repaired
        hook_configured = [bool]$claude.health.hook_configured
        key_present     = [bool]$claude.health.key_present
        gateway_ok      = [bool]$claude.health.gateway_ok
    }
    if ($claude.error) { $report["claude_provisioning"]["error"] = [string]$claude.error }
    $json = $report | ConvertTo-Json -Depth 5
}
if (-not $key) { $key = Get-PersonalKey }
if (-not $key) { Write-Output "enrollment pending: the report is sent after the person approves the code"; exit 0 }
$resp = Invoke-RestMethod -Method Post -Uri $uri -ContentType "application/json; charset=utf-8" `
    -Headers @{ Authorization = "Bearer $key" } -Body ([Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec 30
Write-Output ("recorded {0}: {1} app(s), {2} MCP bypass signal(s), {3} via Captain, Codex hook enforced: {4}" -f `
    $resp.recorded, $resp.apps, $resp.bypass_signals, $resp.via_captain, $resp.codex_hook_enforced)
