<#
  Captain desktop agent: shared helpers for ENROLLING a person and PROVISIONING an AI app.
  Dot-sourced by Invoke-CaptainDesktopAgent.ps1; never run by itself.

  The agent is a provisioning and monitoring component, NOT a governance engine: it decides
  nothing about prompts. It connects an app to the Captain gateway (where every policy is
  enforced), checks the connection and puts it back if it was removed.

  Enrollment (device code): the agent asks Captain for a short code, opens the console page
  where the PERSON signs in as usual and approves it, and then receives THAT PERSON's own
  Captain key, encrypted so that only this process can open it. Nobody copies or types a key.

  Windows PowerShell 5.1 compatible (the version every Windows 10/11 computer has).
#>

$script:CaptainDir = Join-Path $env:USERPROFILE ".captain"
$script:KeyPath = Join-Path $script:CaptainDir "key"
$script:AgentHome = Join-Path $env:LOCALAPPDATA "Stixis\CaptainAgent"
$script:StatePath = Join-Path $script:AgentHome "state.json"

# Desktop QA only: set by the agent when the package it came in was built for a closed test
# network (captain.json "allowInsecureHttp"). Never set in a production package.
$script:AllowInsecureHttp = $false
# From the downloaded package: lets this agent ASK to enrol. A person still approves the code.
$script:InstallToken = $null

function Assert-CaptainUrl([string]$url) {
    $u = [Uri]$url.TrimEnd("/")
    if ($u.Scheme -ne "https" -and -not $script:AllowInsecureHttp -and $u.Host -notin @("127.0.0.1", "localhost", "::1")) {
        throw "Captain's address must use https."
    }
    return $u.AbsoluteUri.TrimEnd("/")
}

function Set-UserOnlyAcl([string]$path) {
    # Only this person (and the system) can read the file. Inherited access is removed.
    & icacls.exe $path /inheritance:r /grant:r "$($env:USERNAME):(F)" "SYSTEM:(F)" | Out-Null
}

function Get-AgentState {
    if (Test-Path -LiteralPath $script:StatePath) {
        try { return (Get-Content -LiteralPath $script:StatePath -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { }
    }
    return [pscustomobject]@{}
}

function Save-AgentState($state) {
    New-Item -ItemType Directory -Force -Path $script:AgentHome | Out-Null
    $state | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $script:StatePath -Encoding UTF8
}

function Get-PersonalKey {
    if (-not (Test-Path -LiteralPath $script:KeyPath)) { return $null }
    $k = (Get-Content -LiteralPath $script:KeyPath -Raw).Trim()
    if ($k -match "^cpt_") { return $k } else { return $null }
}

function Save-PersonalKey([string]$key) {
    New-Item -ItemType Directory -Force -Path $script:CaptainDir | Out-Null
    # Written as one line without a byte-order mark: the Codex helper and the hook read it as is.
    [IO.File]::WriteAllText($script:KeyPath, $key, (New-Object Text.UTF8Encoding($false)))
    Set-UserOnlyAcl $script:KeyPath
}

function Show-Notice([string]$title, [string]$text) {
    # A balloon in the notification area. Never fatal: the work does not depend on it.
    try {
        Add-Type -AssemblyName System.Windows.Forms
        $n = New-Object System.Windows.Forms.NotifyIcon
        $n.Icon = [System.Drawing.SystemIcons]::Information
        $n.BalloonTipTitle = $title
        $n.BalloonTipText = $text
        $n.Visible = $true
        $n.ShowBalloonTip(15000)
        Start-Sleep -Seconds 2
        $n.Dispose()
    } catch { }
}

function Invoke-CaptainApi([string]$method, [string]$base, [string]$path, [string]$key, $body) {
    $headers = @{}
    if ($key) { $headers["Authorization"] = "Bearer $key" }
    elseif ($script:InstallToken) { $headers["X-Captain-Install-Token"] = $script:InstallToken }
    $args = @{
        Method = $method; Uri = ($base + $path); Headers = $headers
        TimeoutSec = 20
    }
    if ($null -ne $body) {
        $args.ContentType = "application/json; charset=utf-8"
        $args.Body = [Text.Encoding]::UTF8.GetBytes(($body | ConvertTo-Json -Depth 6 -Compress))
    }
    return Invoke-RestMethod @args
}

function Invoke-Enrollment {
    <#
      Returns $true when this computer now holds the person's own key. $false when the person
      did not approve in time (nothing is changed; the next run asks again).
    #>
    param(
        [Parameter(Mandatory)][string]$GatewayUrl,
        [string]$FleetKey,  # optional: a package install token is used when there is none
        [Parameter(Mandatory)][string]$App,
        [int]$WaitSeconds = 240
    )
    $gw = Assert-CaptainUrl $GatewayUrl
    if (-not $FleetKey -and -not $script:InstallToken) { throw "No install code: download the agent again from Connect Your Tools." }
    # A key pair made for THIS request: the private half never leaves this process, so the
    # key Captain sends back can be opened here and nowhere else.
    $rsa = New-Object System.Security.Cryptography.RSACryptoServiceProvider(2048)
    try {
        $p = $rsa.ExportParameters($false)
        $start = Invoke-CaptainApi "Post" $gw "/v1/desktop/enroll/start" $FleetKey @{
            app = $App
            label = $env:COMPUTERNAME
            public_key = @{ n = [Convert]::ToBase64String($p.Modulus); e = [Convert]::ToBase64String($p.Exponent) }
        }
        $page = [string]$start.verification_uri
        if (-not $page) { throw "Captain did not say where to approve (set CAPTAIN_PUBLIC_CONSOLE_URL)." }
        $url = "$page`?code=$([Uri]::EscapeDataString([string]$start.user_code))"
        Show-Notice "Connect $App to Captain" "Approve the code $($start.user_code) in the page that just opened."
        Start-Process $url
        $until = (Get-Date).AddSeconds([Math]::Min($WaitSeconds, [int]$start.expires_in))
        while ((Get-Date) -lt $until) {
            Start-Sleep -Seconds ([int]$start.interval)
            $r = Invoke-CaptainApi "Post" $gw "/v1/desktop/enroll/poll" $FleetKey @{ device_code = [string]$start.device_code }
            if ($r.status -eq "approved") {
                $key = [Text.Encoding]::UTF8.GetString($rsa.Decrypt([Convert]::FromBase64String([string]$r.encrypted_key), $true))
                if ($key -notmatch "^cpt_") { throw "Captain sent something that is not a key." }
                Save-PersonalKey $key
                return $true
            }
            if ($r.status -in @("denied", "expired")) { return $false }
        }
        return $false
    } finally { $rsa.Dispose() }
}

function Test-CaptainConnection([string]$GatewayUrl, [string]$Key) {
    # Is the personal key accepted by the gateway, and whose is it? Sends nothing but the key.
    try {
        $s = Invoke-CaptainApi "Get" (Assert-CaptainUrl $GatewayUrl) "/v1/governance/status" $Key $null
        return [pscustomobject]@{ ok = [bool]$s.principal; principal = [string]$s.principal; models = @($s.allowed_models) }
    } catch {
        return [pscustomobject]@{ ok = $false; principal = ""; models = @() }
    }
}
