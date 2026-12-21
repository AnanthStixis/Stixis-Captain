<#
.SYNOPSIS
  Captain hook for the Codex desktop app. Checks every prompt before it reaches the model
  and reports the tokens each model request used.

.DESCRIPTION
  Codex runs this script for three events and passes the event as JSON on stdin:

    UserPromptSubmit  The full prompt text. Sent to Captain (POST /v1/hook/codex/check).
                      Allowed: exit 0, print nothing (anything printed becomes model context).
                      Blocked: exit 2 and the reason on stderr. Codex shows the reason and
                      sends nothing to the model.
    PostModelRequest  Token counts for one finished model request. Sent to Captain
                      (POST /v1/hook/codex/usage). Never blocks. If Captain cannot be reached
                      the counts wait in a local file and are sent on the next run.
    PreModelRequest   Ignored.

  ROUTED INSTALLS ("routed": true in codex-hook.json): Codex's model calls go through the Captain
  gateway, which inspects, masks and meters them. This script then sends no prompt text and no
  token counts (they would be counted twice); it only asks Captain whether routing is intact
  (UserPromptSubmit) and reports which response each model request returned (PostModelRequest),
  so a call that went around the gateway is detected.

  FAILS CLOSED. For a prompt, any problem (no key, no config, Captain unreachable, a slow or
  odd answer, an unexpected error) blocks the prompt. Codex itself lets a prompt through when a
  hook crashes, hangs or is missing, so this script never lets an error escape: the only
  outcomes for a prompt are exit 0 after Captain said ALLOW, or exit 2.

  If Captain requires personal data in a prompt to be masked, the prompt is blocked: a Codex
  hook cannot rewrite a prompt, so masked text cannot be substituted.

  The prompt is sent to Captain only to be checked. It is never written to disk by this script.
  Only token counts and ids are queued locally.

.NOTES
  Configuration (no secrets in the command line):
    %ProgramData%\Captain\codex-hook.json   {"captain_url": "https://captain.corp.example"}
    The person's Captain key: %USERPROFILE%\.captain\key (one line), or CAPTAIN_KEY.
    CAPTAIN_URL overrides the config file.
#>
$ErrorActionPreference = "Stop"
$TimeoutSec = 10
$QueueDir = Join-Path $env:LOCALAPPDATA "Captain"
$QueueFile = Join-Path $QueueDir "codex-usage-queue.jsonl"
$MaxQueued = 500

function Stop-Prompt([string]$why) {
    [Console]::Error.WriteLine("Blocked by Captain: $why")
    exit 2
}

function Get-CaptainUrl {
    $u = $env:CAPTAIN_URL
    $qa = $false
    $cfg = Join-Path $env:ProgramData "Captain\codex-hook.json"
    if (Test-Path -LiteralPath $cfg) {
        $c = Get-Content -LiteralPath $cfg -Raw -Encoding UTF8 | ConvertFrom-Json
        if (-not $u) { $u = [string]$c.captain_url }
        $qa = ($c.allow_insecure_http -eq $true)  # closed QA network only, written by the agent
    }
    if (-not $u) { throw "Captain is not configured on this computer." }
    $uri = [Uri]$u.TrimEnd("/")
    if ($uri.Scheme -ne "https" -and -not $qa -and $uri.Host -notin @("127.0.0.1", "localhost", "::1")) {
        throw "Captain's address must use https."
    }
    return $uri.AbsoluteUri.TrimEnd("/")
}

# True when this Codex install sends its model calls THROUGH the Captain gateway (set by the
# Captain agent, never by hand). The gateway then inspects and meters every call itself, so this
# script stops doing both (nothing is checked or counted twice) and only proves the routing.
function Get-Routed {
    $cfg = Join-Path $env:ProgramData "Captain\codex-hook.json"
    if (-not (Test-Path -LiteralPath $cfg)) { return $false }
    try { return ((Get-Content -LiteralPath $cfg -Raw -Encoding UTF8 | ConvertFrom-Json).routed -eq $true) }
    catch { return $false }
}

function Get-CaptainKey {
    $k = $env:CAPTAIN_KEY
    if (-not $k) {
        $f = Join-Path $env:USERPROFILE ".captain\key"
        if (Test-Path -LiteralPath $f) { $k = (Get-Content -LiteralPath $f -Raw).Trim() }
    }
    if (-not $k) { throw "No Captain key for this person is installed." }
    return $k
}

function Send-Captain([string]$path, [hashtable]$body) {
    $json = $body | ConvertTo-Json -Depth 6 -Compress
    return Invoke-RestMethod -Method Post -Uri ((Get-CaptainUrl) + $path) `
        -ContentType "application/json; charset=utf-8" `
        -Headers @{ Authorization = "Bearer $(Get-CaptainKey)" } `
        -Body ([Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec $TimeoutSec
}

function Add-Queue([string]$line) {
    New-Item -ItemType Directory -Force -Path $QueueDir | Out-Null
    $lines = @()
    if (Test-Path -LiteralPath $QueueFile) { $lines = @(Get-Content -LiteralPath $QueueFile -Encoding UTF8) }
    $lines = @($lines + $line) | Select-Object -Last $MaxQueued
    Set-Content -LiteralPath $QueueFile -Value $lines -Encoding UTF8
}

function Send-Queued {
    if (-not (Test-Path -LiteralPath $QueueFile)) { return }
    $left = @()
    foreach ($line in @(Get-Content -LiteralPath $QueueFile -Encoding UTF8)) {
        if (-not $line) { continue }
        try {
            $b = @{}
            ($line | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $b[$_.Name] = $_.Value }
            Send-Captain "/v1/hook/codex/usage" $b | Out-Null
        } catch { $left += $line }
    }
    if ($left.Count) { Set-Content -LiteralPath $QueueFile -Value $left -Encoding UTF8 }
    else { Remove-Item -LiteralPath $QueueFile -Force -ErrorAction SilentlyContinue }
}

function Get-Int($v) { if ($null -eq $v) { return $null } else { return [int64]$v } }

function Invoke-PromptCheck($e) {
    try {
        $routed = Get-Routed
        $text = [string]$e.prompt
        if (-not $routed -and -not $text.Trim()) { return }  # nothing to send to a model
        # Routed: NO prompt text leaves this computer through the hook; the gateway sees the
        # real model call. Captain only answers whether routing is still intact.
        $body = @{ session_id = [string]$e.session_id; turn_id = [string]$e.turn_id; model = [string]$e.model }
        if ($routed) { $body.routed = $true } else { $body.text = $text }
        $r = Send-Captain "/v1/hook/codex/check" $body
        if ($r.allowed -eq $true -and $r.decision -eq "ALLOW") { exit 0 }
        $msg = [string]$r.message
        if (-not $msg) { $msg = "company policy" }
        Stop-Prompt $msg
    } catch {
        Stop-Prompt "Captain could not check this prompt, so it was not sent. Try again, or contact your administrator."
    }
}

function Invoke-RoutedReport($e) {
    # Proof, not accounting: which response did Codex get? The gateway checks it served it.
    try {
        if ($null -eq $e.response_id) { exit 0 }
        Send-Captain "/v1/hook/codex/routed" @{
            response_id = [string]$e.response_id
            session_id  = [string]$e.session_id
            turn_id     = [string]$e.turn_id
            status      = [string]$e.status
        } | Out-Null
    } catch { }  # never interrupt work; an unreachable Captain means nothing was verified
    exit 0
}

function Invoke-UsageReport($e) {
    try {
        $u = $e.token_usage
        if ($null -eq $u -or $null -eq $e.request_id) { return }
        $tu = @{ input_tokens = (Get-Int $u.input_tokens); output_tokens = (Get-Int $u.output_tokens) }
        foreach ($p in @(@("cached_input_tokens", "cached_input_tokens"),
                         @("cache_write_input_tokens", "cache_write_input_tokens"),
                         @("reasoning_output_tokens", "reasoning_output_tokens"),
                         @("total_tokens", "total_tokens"))) {
            $v = Get-Int $u.($p[0])
            if ($null -ne $v) { $tu[$p[1]] = $v }
        }
        $attempt = Get-Int $e.attempt_number
        if ($null -eq $attempt) { $attempt = 1 }
        $body = @{
            request_id     = [string]$e.request_id
            attempt_number = $attempt
            response_id    = [string]$e.response_id
            session_id     = [string]$e.session_id
            turn_id        = [string]$e.turn_id
            model          = [string]$e.model
            status         = [string]$e.status
            token_usage    = $tu
        }
        try {
            Send-Queued
            Send-Captain "/v1/hook/codex/usage" $body | Out-Null
        } catch {
            Add-Queue ($body | ConvertTo-Json -Depth 6 -Compress)
        }
    } catch { }  # a usage report must never interrupt work
    exit 0
}

try {
    [Console]::InputEncoding = [Text.Encoding]::UTF8
    $raw = [Console]::In.ReadToEnd()
    $event = $raw | ConvertFrom-Json
} catch {
    # Cannot even read the event. If it was a prompt we cannot tell, so stop it.
    Stop-Prompt "Captain could not read this request, so it was not sent."
}

switch ([string]$event.hook_event_name) {
    "UserPromptSubmit" { Invoke-PromptCheck $event }
    "PostModelRequest" { if (Get-Routed) { Invoke-RoutedReport $event } else { Invoke-UsageReport $event } }
    default { exit 0 }
}
exit 0
