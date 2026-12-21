<#
  Captain desktop agent: the Codex Desktop provisioner. Dot-sourced by the agent.

  One file per app, each with the same four functions, so Claude Desktop and others are added
  as `apps\<name>.ps1` without touching the agent:
    Get-<App>Detect       is the app on this computer?
    Set-<App>Provision    connect it to Captain (idempotent)
    Get-<App>Health       is it connected, and does Captain accept it?
    Repair-<App>          put back ONLY what Captain itself wrote, if it was removed or changed

  What it does to Codex: Codex's own, supported configuration (~/.codex/config.toml) gets a
  custom model provider whose address is the Captain gateway and whose key is read from
  %USERPROFILE%\.captain\key by Codex's own `auth.command` hook. The gateway then inspects, masks,
  meters and enforces policy on every model request. This script governs nothing itself.

  Honest limits: a person can still edit their own config.toml. Nothing here PREVENTS that; the
  agent notices at its next run, puts Captain's block back, and the routed hook reports any model
  request that did not pass through the gateway (detected after the fact, not prevented).
#>

$script:CodexDir = Join-Path $env:USERPROFILE ".codex"
$script:CodexConfig = Join-Path $script:CodexDir "config.toml"
$script:TopStart = "# >>> captain managed (top) >>>"
$script:TopEnd = "# <<< captain managed (top) <<<"
$script:TblStart = "# >>> captain managed (provider) >>>"
$script:TblEnd = "# <<< captain managed (provider) <<<"

function Get-CodexDetect {
    $found = $false
    try { $found = [bool](Get-AppxPackage -Name "*Codex*" -ErrorAction SilentlyContinue | Select-Object -First 1) } catch { }
    if (-not $found) { $found = @(Get-Process -Name "Codex" -ErrorAction SilentlyContinue).Count -gt 0 }
    if (-not $found) { $found = Test-Path -LiteralPath $script:CodexDir }
    return $found
}

function Remove-ManagedBlock([string]$text, [string]$start, [string]$end) {
    $pattern = "(?ms)^" + [regex]::Escape($start) + ".*?^" + [regex]::Escape($end) + "\r?\n?"
    return [regex]::Replace($text, $pattern, "")
}

function New-CodexConfigText([string]$existing, [string]$GatewayUrl) {
    # The user's own settings are kept. Only Captain's two marked blocks are replaced.
    $t = Remove-ManagedBlock $existing $script:TopStart $script:TopEnd
    $t = Remove-ManagedBlock $t $script:TblStart $script:TblEnd
    # A top-level model_provider of their own would be a duplicate key (invalid TOML): park it.
    $t = [regex]::Replace($t, "(?m)^(\s*)model_provider\s*=", '$1# captain-parked: model_provider =')
    $base = (Assert-CaptainUrl $GatewayUrl) + "/v1"
    $top = $script:TopStart + "`n" + 'model_provider = "captain"' + "`n" + $script:TopEnd + "`n"
    $tbl = @(
        $script:TblStart,
        "# Written by the Captain desktop agent. Changes inside this block are put back.",
        "[model_providers.captain]",
        'name = "Stixis Captain"',
        "base_url = '$base'",
        'wire_api = "responses"',
        "supports_websockets = false",
        'http_headers = { "X-Captain-Channel" = "desktop" }',
        "[model_providers.captain.auth]",
        'command = "powershell.exe"',
        "args = ['-NoProfile','-NonInteractive','-Command','(Get-Content -Raw -LiteralPath (Join-Path `$env:USERPROFILE `".captain\key`")).Trim()']",
        "timeout_ms = 10000",
        "refresh_interval_ms = 300000",
        $script:TblEnd
    ) -join "`n"
    return $top + $t.TrimEnd() + "`n`n" + $tbl + "`n"
}

function Set-CodexProvision {
    param([Parameter(Mandatory)][string]$GatewayUrl)
    New-Item -ItemType Directory -Force -Path $script:CodexDir | Out-Null
    $old = ""
    if (Test-Path -LiteralPath $script:CodexConfig) {
        $old = Get-Content -LiteralPath $script:CodexConfig -Raw -Encoding UTF8
        $bak = "$($script:CodexConfig).captain-backup"
        if (-not (Test-Path -LiteralPath $bak)) { Copy-Item -LiteralPath $script:CodexConfig -Destination $bak }
    }
    $new = New-CodexConfigText $old $GatewayUrl
    if ($new -ne $old) {
        [IO.File]::WriteAllText($script:CodexConfig, $new, (New-Object Text.UTF8Encoding($false)))
    }
    # The hook runs in "routed" mode: it sends no prompt text, only proves routing was intact.
    $dir = Join-Path $env:ProgramData "Captain"
    try {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $c = [ordered]@{ captain_url = (Assert-CaptainUrl $GatewayUrl); routed = $true }
        if ($script:AllowInsecureHttp) { $c["allow_insecure_http"] = $true }
        $cfg = $c | ConvertTo-Json -Compress
        [IO.File]::WriteAllText((Join-Path $dir "codex-hook.json"), $cfg, (New-Object Text.UTF8Encoding($false)))
    } catch {
        # Writing under ProgramData needs rights: when IT deploys the hook and this file, skip.
    }
}

function Get-CodexHealth {
    param([Parameter(Mandatory)][string]$GatewayUrl)
    $cfgText = ""
    if (Test-Path -LiteralPath $script:CodexConfig) { $cfgText = Get-Content -LiteralPath $script:CodexConfig -Raw -Encoding UTF8 }
    $base = (Assert-CaptainUrl $GatewayUrl) + "/v1"
    $top = $cfgText.Contains($script:TopStart) -and ($cfgText -match '(?m)^model_provider\s*=\s*"captain"')
    $tbl = $cfgText.Contains($script:TblStart) -and $cfgText.Contains("base_url = '$base'")
    $key = Get-PersonalKey
    $conn = if ($key) { Test-CaptainConnection $GatewayUrl $key } else { [pscustomobject]@{ ok = $false; principal = ""; models = @() } }
    return [ordered]@{
        config_routed = [bool]($top -and $tbl)  # Codex is pointed at the gateway
        key_present   = [bool]$key
        gateway_ok    = [bool]$conn.ok          # the gateway accepts this person's key
    }
}

function Repair-Codex {
    param([Parameter(Mandatory)][string]$GatewayUrl)
    $h = Get-CodexHealth -GatewayUrl $GatewayUrl
    if ($h.config_routed) { return $false }
    Set-CodexProvision -GatewayUrl $GatewayUrl
    return $true
}
