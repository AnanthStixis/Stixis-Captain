<#
  Captain desktop agent: the Claude Desktop provisioner. Dot-sourced by the agent.

  Same four functions as every app (see codex.ps1) plus a safe removal:
    Get-ClaudeDetect       is Claude Desktop on this computer?
    Set-ClaudeProvision    put Captain's prompt-check hook into Claude's settings (idempotent)
    Get-ClaudeHealth       is the hook in place, and does Captain accept this person's key?
    Repair-Claude          put back ONLY what Captain itself wrote, if it was removed or changed
    Remove-ClaudeProvision take Captain's entry out again, leaving everything else as it was

  What it does: Claude Desktop's Code tab reads the same settings as Claude Code
  (~/.claude/settings.json), including hooks. The agent adds ONE UserPromptSubmit hook that runs
  Captain-ClaudeHook.ps1, which asks the Captain gateway whether each prompt may go to Claude.
  The person keeps their own Claude sign-in and subscription: no sign-in, token or billing is
  touched, and no model request is routed anywhere. The same one personal key as every other
  desktop app (%USERPROFILE%\.captain\key) identifies the person. This script governs nothing.

  Safe by construction:
    * Everything the person already has in settings.json (other settings, other hooks, even other
      hooks in the same group) is kept. Only a hook that runs Captain-ClaudeHook.ps1 is replaced.
    * Running it again changes nothing (no duplicate hook, no rewrite when already correct).
    * A settings.json that is not valid JSON is MOVED to a new, uniquely named backup first; an
      existing backup is never overwritten. A valid one is copied once to settings.json.captain-backup.

  Honest limits: only the Code tab runs local hooks. Claude Desktop's Chat and Cowork tabs do not,
  so they are NOT covered by this. A person can still edit their own settings; nothing here
  PREVENTS that. The agent notices at its next run and puts Captain's entry back (detection and
  repair). For enforcement, IT places the hook in Claude Code's managed settings.
#>

$script:ClaudeAppsDir = $PSScriptRoot
$script:ClaudeDir = Join-Path $env:USERPROFILE ".claude"
$script:ClaudeSettings = Join-Path $script:ClaudeDir "settings.json"
$script:ClaudeHookSource = Join-Path (Split-Path -Parent $script:ClaudeAppsDir) "claude\Captain-ClaudeHook.ps1"
$script:ClaudeHookDir = Join-Path $script:CaptainDir "hooks"
$script:ClaudeHookScript = Join-Path $script:ClaudeHookDir "Captain-ClaudeHook.ps1"
$script:ClaudeHookConfig = Join-Path $script:CaptainDir "claude-hook.json"
$script:ClaudeMarker = "Captain-ClaudeHook.ps1"

function Get-ClaudeDetect {
    foreach ($p in @("$env:LOCALAPPDATA\AnthropicClaude\claude.exe", "$env:LOCALAPPDATA\Programs\claude\Claude.exe")) {
        if (Test-Path -LiteralPath $p) { return $true }
    }
    try { if (Get-AppxPackage -Name "*Claude*" -ErrorAction SilentlyContinue | Select-Object -First 1) { return $true } } catch { }
    return (@(Get-Process -Name "claude" -ErrorAction SilentlyContinue).Count -gt 0)
}

function Read-ClaudeSettings {
    # state: missing | valid | invalid. A blank file is a valid, empty settings object.
    if (-not (Test-Path -LiteralPath $script:ClaudeSettings)) { return @{ state = "missing"; obj = $null; text = "" } }
    $text = Get-Content -LiteralPath $script:ClaudeSettings -Raw -Encoding UTF8
    if (-not $text -or -not $text.Trim()) { return @{ state = "valid"; obj = (New-Object psobject); text = "" } }
    try {
        $o = $text | ConvertFrom-Json
        if ($o -is [pscustomobject]) { return @{ state = "valid"; obj = $o; text = $text } }
    } catch { }
    return @{ state = "invalid"; obj = $null; text = $text }
}

function New-ClaudeHookItem {
    # Exec form (no shell): needs neither Git for Windows nor a profile. onFailure=block makes a
    # crashed, missing or timed-out hook stop the prompt instead of letting it through.
    return [pscustomobject][ordered]@{
        type      = "command"
        command   = "powershell.exe"
        args      = @("-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", $script:ClaudeHookScript)
        timeout   = 20
        onFailure = "block"
    }
}

function Test-CaptainHookItem($item) {
    $s = ([string]$item.command) + " " + ((@($item.args) | ForEach-Object { [string]$_ }) -join " ")
    return $s.Contains($script:ClaudeMarker)
}

function Test-CaptainHookCurrent($item) {
    # The entry is exactly what this agent writes today.
    $a = @($item.args | ForEach-Object { [string]$_ })
    $want = @("-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", $script:ClaudeHookScript)
    return ([string]$item.command -eq "powershell.exe") -and ($a.Count -eq $want.Count) -and
        (-not (Compare-Object $a $want -CaseSensitive)) -and ([string]$item.onFailure -eq "block")
}

function Get-ClaudeCaptainItems($obj) {
    $found = @()
    if ($obj -and ($obj.PSObject.Properties.Name -contains "hooks") -and $obj.hooks -and
        ($obj.hooks.PSObject.Properties.Name -contains "UserPromptSubmit")) {
        foreach ($g in @($obj.hooks.UserPromptSubmit)) {
            foreach ($h in @($g.hooks)) { if ($h -and (Test-CaptainHookItem $h)) { $found += $h } }
        }
    }
    return $found
}

function Remove-ClaudeCaptainItems($obj) {
    # Drop Captain's hook from every UserPromptSubmit group; keep the person's own hooks and
    # groups. Returns $true when something was removed.
    $changed = $false
    if (-not ($obj.PSObject.Properties.Name -contains "hooks") -or -not $obj.hooks) { return $false }
    if (-not ($obj.hooks.PSObject.Properties.Name -contains "UserPromptSubmit")) { return $false }
    $groups = @()
    foreach ($g in @($obj.hooks.UserPromptSubmit)) {
        $own = @(); $had = $false
        foreach ($h in @($g.hooks)) { if ($h -and (Test-CaptainHookItem $h)) { $had = $true } else { $own += $h } }
        if (-not $had) { $groups += $g; continue }
        $changed = $true
        if ($own.Count -gt 0) { $g.hooks = @($own); $groups += $g }
    }
    if ($groups.Count -gt 0) { $obj.hooks.UserPromptSubmit = @($groups) }
    else { $obj.hooks.PSObject.Properties.Remove("UserPromptSubmit") }
    if (-not @($obj.hooks.PSObject.Properties).Count) { $obj.PSObject.Properties.Remove("hooks") }
    return $changed
}

function Write-ClaudeSettings($obj) {
    New-Item -ItemType Directory -Force -Path $script:ClaudeDir | Out-Null
    $json = ConvertTo-Json -InputObject $obj -Depth 30
    [IO.File]::WriteAllText($script:ClaudeSettings, $json + "`n", (New-Object Text.UTF8Encoding($false)))
}

function Get-UniqueBackupPath([string]$prefix) {
    $stamp = (Get-Date).ToString("yyyyMMddHHmmss")
    $p = "$prefix-$stamp"
    $n = 1
    while (Test-Path -LiteralPath $p) { $p = "$prefix-$stamp-$n"; $n++ }  # never overwrite
    return $p
}

function Sync-ClaudeHookFiles([string]$GatewayUrl) {
    if (-not (Test-Path -LiteralPath $script:ClaudeHookSource)) { throw "Captain's Claude hook script is missing from the agent package." }
    New-Item -ItemType Directory -Force -Path $script:ClaudeHookDir | Out-Null
    $same = $false
    if (Test-Path -LiteralPath $script:ClaudeHookScript) {
        $same = (Get-FileHash -LiteralPath $script:ClaudeHookScript -Algorithm SHA256).Hash -eq
                (Get-FileHash -LiteralPath $script:ClaudeHookSource -Algorithm SHA256).Hash
    }
    if (-not $same) { Copy-Item -LiteralPath $script:ClaudeHookSource -Destination $script:ClaudeHookScript -Force }
    $c = [ordered]@{ captain_url = (Assert-CaptainUrl $GatewayUrl) }
    if ($script:AllowInsecureHttp) { $c["allow_insecure_http"] = $true }
    $cfg = $c | ConvertTo-Json -Compress
    $cur = $null
    if (Test-Path -LiteralPath $script:ClaudeHookConfig) { $cur = (Get-Content -LiteralPath $script:ClaudeHookConfig -Raw -Encoding UTF8).Trim() }
    if ($cur -ne $cfg) { [IO.File]::WriteAllText($script:ClaudeHookConfig, $cfg, (New-Object Text.UTF8Encoding($false))) }
}

function Set-ClaudeProvision {
    param([Parameter(Mandatory)][string]$GatewayUrl)
    Sync-ClaudeHookFiles $GatewayUrl
    $s = Read-ClaudeSettings
    if ($s.state -eq "invalid") {
        # Move (not copy) so the path is free, to a name nothing else has. Never overwrites.
        Move-Item -LiteralPath $script:ClaudeSettings -Destination (Get-UniqueBackupPath "$($script:ClaudeSettings).captain-invalid") 
        $s = @{ state = "missing"; obj = $null; text = "" }
    }
    $obj = if ($s.obj) { $s.obj } else { New-Object psobject }
    if ($s.state -eq "valid" -and $s.text) {
        $bak = "$($script:ClaudeSettings).captain-backup"
        if (-not (Test-Path -LiteralPath $bak)) { Copy-Item -LiteralPath $script:ClaudeSettings -Destination $bak }
    }
    $ours = @(Get-ClaudeCaptainItems $obj)
    if ($ours.Count -eq 1 -and (Test-CaptainHookCurrent $ours[0])) { return }  # already correct: write nothing
    [void](Remove-ClaudeCaptainItems $obj)  # a changed or duplicated entry is replaced, not stacked
    if (-not ($obj.PSObject.Properties.Name -contains "hooks") -or -not $obj.hooks) {
        $obj | Add-Member -NotePropertyName hooks -NotePropertyValue (New-Object psobject) -Force
    }
    $group = [pscustomobject]@{ hooks = @(New-ClaudeHookItem) }
    if ($obj.hooks.PSObject.Properties.Name -contains "UserPromptSubmit") {
        $obj.hooks.UserPromptSubmit = @(@($obj.hooks.UserPromptSubmit) + $group)
    } else {
        $obj.hooks | Add-Member -NotePropertyName UserPromptSubmit -NotePropertyValue @($group) -Force
    }
    Write-ClaudeSettings $obj
}

function Get-ClaudeHealth {
    param([Parameter(Mandatory)][string]$GatewayUrl)
    $s = Read-ClaudeSettings
    $entry = $false
    if ($s.state -eq "valid") {
        $ours = @(Get-ClaudeCaptainItems $s.obj)
        $entry = ($ours.Count -eq 1) -and (Test-CaptainHookCurrent $ours[0])
    }
    $script_ok = $false
    if ((Test-Path -LiteralPath $script:ClaudeHookScript) -and (Test-Path -LiteralPath $script:ClaudeHookSource)) {
        $script_ok = (Get-FileHash -LiteralPath $script:ClaudeHookScript -Algorithm SHA256).Hash -eq
                     (Get-FileHash -LiteralPath $script:ClaudeHookSource -Algorithm SHA256).Hash
    }
    $addr = $false
    try {
        if (Test-Path -LiteralPath $script:ClaudeHookConfig) {
            $c = Get-Content -LiteralPath $script:ClaudeHookConfig -Raw -Encoding UTF8 | ConvertFrom-Json
            $addr = ([string]$c.captain_url).TrimEnd("/") -eq (Assert-CaptainUrl $GatewayUrl)
        }
    } catch { }
    $key = Get-PersonalKey
    $conn = if ($key) { Test-CaptainConnection $GatewayUrl $key } else { [pscustomobject]@{ ok = $false } }
    return [ordered]@{
        hook_configured = [bool]($entry -and $script_ok -and $addr)  # entry + script + address
        key_present     = [bool]$key
        gateway_ok      = [bool]$conn.ok
    }
}

function Repair-Claude {
    param([Parameter(Mandatory)][string]$GatewayUrl)
    $h = Get-ClaudeHealth -GatewayUrl $GatewayUrl
    if ($h.hook_configured) { return $false }
    Set-ClaudeProvision -GatewayUrl $GatewayUrl
    return $true
}

function Remove-ClaudeProvision {
    # Takes out only Captain's hook entry, script and address file. The key is shared with the
    # other desktop apps and is not touched. Everything else in settings.json stays.
    $s = Read-ClaudeSettings
    if ($s.state -eq "valid" -and $s.obj -and (Remove-ClaudeCaptainItems $s.obj)) { Write-ClaudeSettings $s.obj }
    foreach ($f in @($script:ClaudeHookScript, $script:ClaudeHookConfig)) {
        if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force }
    }
}
