<#
.SYNOPSIS
  Captain prompt check for Claude Desktop's Code tab (and Claude Code). Windows PowerShell 5.1.

.DESCRIPTION
  Claude runs this script for the UserPromptSubmit event and passes the event as JSON on stdin.
  The prompt is sent to Captain's gateway (POST /v1/hook/claude/check) to be checked: work is
  allowed; personal use, secrets, personal data that policy says to mask, and prompt injection
  are blocked.
    Allowed: exit 0, print nothing (anything printed would become model context).
    Blocked: exit 2 and the reason on stderr. Claude shows the reason and does not send the
             turn to the model.

  FAILS CLOSED. For a prompt, any problem (no key, no config, Captain unreachable, a slow or odd
  answer, an unexpected error) blocks the prompt. The only outcomes are exit 0 after Captain said
  ALLOW, or exit 2.

  A hook cannot rewrite a prompt, so when policy says personal data must be masked the prompt is
  blocked ("not sent"), never claimed to be masked. A prompt larger than Captain accepts (100,000
  characters) is blocked rather than cut, so nothing unchecked is ever sent.

  The prompt is sent to Captain only to be checked. This script never writes it to disk.

  Limits, stated plainly: it covers prompts typed into the Code tab. Claude Desktop's Chat and
  Cowork tabs do not run local hooks. Claude sends the first message of a session in a separate
  request to title the session, so the first prompt of a session can reach Anthropic even when
  this hook blocks the turn. A person can edit their own settings; the Captain desktop agent
  notices at its next run and puts Captain's entry back (detection and repair, not prevention).

.NOTES
  Configuration (no secrets on the command line):
    %USERPROFILE%\.captain\claude-hook.json   {"captain_url": "https://captain.corp.example"}
    The person's Captain key: %USERPROFILE%\.captain\key (one line), or CAPTAIN_KEY.
  Both are written by the Captain desktop agent. CAPTAIN_URL overrides the config file.
#>
$ErrorActionPreference = "Stop"
$TimeoutSec = 15

function Stop-Prompt([string]$why) {
    [Console]::Error.WriteLine("Blocked by Captain: $why")
    exit 2
}

function Get-CaptainUrl {
    $u = $env:CAPTAIN_URL
    $qa = $false
    $cfg = Join-Path $env:USERPROFILE ".captain\claude-hook.json"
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

function Get-CaptainKey {
    $k = $env:CAPTAIN_KEY
    if (-not $k) {
        $f = Join-Path $env:USERPROFILE ".captain\key"
        if (Test-Path -LiteralPath $f) { $k = (Get-Content -LiteralPath $f -Raw).Trim() }
    }
    if (-not $k) { throw "No Captain key for this person is installed." }
    return $k
}

function Invoke-PromptCheck($e) {
    try {
        $text = [string]$e.prompt
        if (-not $text.Trim()) { return }  # nothing to send to a model
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $body = @{ text = $text; session_id = [string]$e.session_id }
        $ep = [string]$env:CLAUDE_CODE_ENTRYPOINT  # which Claude app ran this hook (client-reported)
        if ($ep -match '^[A-Za-z0-9_.-]{1,40}$') { $body.entrypoint = $ep }
        $json = $body | ConvertTo-Json -Depth 4 -Compress
        $r = Invoke-RestMethod -Method Post -Uri ((Get-CaptainUrl) + "/v1/hook/claude/check") `
            -ContentType "application/json; charset=utf-8" `
            -Headers @{ Authorization = "Bearer $(Get-CaptainKey)" } `
            -Body ([Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec $TimeoutSec
        if ($r.allowed -eq $true -and $r.decision -eq "ALLOW") { exit 0 }
        $msg = [string]$r.message
        if (-not $msg) { $msg = "company policy" }
        Stop-Prompt $msg
    } catch {
        Stop-Prompt "Captain could not check this prompt, so it was not sent. Try again, or contact your administrator."
    }
}

try {
    [Console]::InputEncoding = [Text.Encoding]::UTF8
    $raw = [Console]::In.ReadToEnd()
    $event = $raw | ConvertFrom-Json
} catch {
    # Cannot even read the event. If it was a prompt we cannot tell, so stop it.
    Stop-Prompt "Captain could not read this request, so it was not sent."
}

if ([string]$event.hook_event_name -eq "UserPromptSubmit") { Invoke-PromptCheck $event }
exit 0
