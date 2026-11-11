# Windows PowerShell 5.1+; Python 3.9+ and Windows OpenSSH required.
[CmdletBinding()]
param(
    [switch]$ResetToken,
    [switch]$Configure,
    [ValidateRange(1024,65535)][int]$LocalPort = 8787,
    [ValidateRange(1024,65535)][int]$ServerPort = 8787
)
$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'Mailbridge'
$client = Join-Path $PSScriptRoot 'mailbridge.py'
$state = Join-Path $env:USERPROFILE '.mailbridge'
$configPath = Join-Path $state 'config.json'
$tokenPath = Join-Path $state 'windows-token.xml'
$tunnel = $null
$oldToken = $env:MAILBRIDGE_TOKEN
$exitCode = 0
try {
    if (-not (Test-Path -LiteralPath $client)) { throw 'Place Start-Mailbridge.ps1 beside mailbridge.py.' }
    if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) { throw 'Windows OpenSSH client is required.' }
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $python = 'py'; $pythonArgs = @('-3')
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        $python = 'python'; $pythonArgs = @()
    } else { throw 'Install Python 3.9 or newer, then reopen PowerShell.' }
    & $python @pythonArgs -c 'import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)'
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.9 or newer is required.' }
    New-Item -ItemType Directory -Force -Path $state | Out-Null
    if ($Configure -or -not (Test-Path -LiteralPath $configPath)) {
        $destination = Read-Host 'SSH destination [maildev@192.168.1.78]'
        if (-not $destination) { $destination = 'maildev@192.168.1.78' }
        $address = Read-Host 'Mailbox [auroraixion@hymecymeyseh.fun]'
        if (-not $address) { $address = 'auroraixion@hymecymeyseh.fun' }
        $config = [pscustomobject]@{ address=$address.ToLowerInvariant(); ssh=$destination; url="http://127.0.0.1:$LocalPort" }
    } else {
        $config = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
        if ($PSBoundParameters.ContainsKey('LocalPort')) { $config.url = "http://127.0.0.1:$LocalPort" }
    }
    if ($config.ssh -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.@-]*$') { throw 'Invalid SSH destination. Use user@host or an SSH alias. Run with -Configure to change it.' }
    if ($config.address -notmatch '^[a-z0-9._+\-]+@[a-z0-9._\-]+$') { throw 'Invalid mailbox address. Run with -Configure.' }
    if ($config.url -notmatch '^http://127\.0\.0\.1:([0-9]+)$') { throw 'URL must be http://127.0.0.1:PORT. Run with -Configure.' }
    $port = [int]$Matches[1]
    if ($port -lt 1024 -or $port -gt 65535) { throw 'Invalid local port.' }
    $config | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $configPath
    if ($ResetToken -or -not (Test-Path -LiteralPath $tokenPath)) {
        Write-Host 'Retrieving your saved Mailbridge credential over SSH. Enter your SSH password if prompted.'
        # SSH starts in the login user's home; the local-access installer creates
        # this owner-only copy. Capture stdout so the token is never displayed.
        $retrievedToken = & ssh '-T' $config.ssh 'cat' '.mailbridge/shared.token'
        if ($LASTEXITCODE -ne 0) {
            throw 'Cannot retrieve your saved credential. Ask the administrator to rerun install-local-access.sh for your SSH account.'
        }
        $retrievedToken = ($retrievedToken -join "`n").Trim()
        if ($retrievedToken -notmatch '^[\x21-\x7e]{32,256}$') {
            throw 'SSH returned an invalid credential; no token was saved.'
        }
        $secureToken = ConvertTo-SecureString -String $retrievedToken -AsPlainText -Force
        $retrievedToken = $null
    } else {
        $secureToken = Import-Clixml -LiteralPath $tokenPath
    }
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
    try { $plainToken = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    if ($plainToken -notmatch '^[\x21-\x7e]{32,256}$') { throw 'Invalid token. Run again with -ResetToken.' }
    # Probe before starting SSH. An existing working tunnel can be reused.
    function Test-LocalPort {
        $probe = New-Object Net.Sockets.TcpClient
        try { $probe.Connect('127.0.0.1', $port); return $true }
        catch { return $false }
        finally { $probe.Dispose() }
    }
    if (-not (Test-LocalPort)) {
        Write-Host 'Opening SSH tunnel. Enter your SSH password here if prompted.'
        $sshArgs = @('-T','-N','-o','ExitOnForwardFailure=yes','-o','ServerAliveInterval=30',
                     '-o','ServerAliveCountMax=3','-L',"127.0.0.1:${port}:127.0.0.1:${ServerPort}",$config.ssh)
        $tunnel = Start-Process -FilePath 'ssh' -ArgumentList $sshArgs -NoNewWindow -PassThru
        $deadline = (Get-Date).AddMinutes(2)
        while (-not (Test-LocalPort)) {
            if ($tunnel.HasExited) { throw 'SSH exited. Check the SSH error above.' }
            if ((Get-Date) -gt $deadline) { throw 'Timed out waiting for SSH login.' }
            Start-Sleep -Milliseconds 250
        }
    }
    $env:MAILBRIDGE_TOKEN = $plainToken
    # Client uses localhost directly, bypasses proxies, and refuses redirects.
    & $python @pythonArgs $client '--config' $configPath health
    if ($LASTEXITCODE -ne 0) { throw 'Health check failed. For HTTP 401, run with -ResetToken to retrieve the current Ubuntu token over SSH.' }
    # Windows DPAPI binds this encrypted secret to the current Windows user/machine.
    $secureToken | Export-Clixml -LiteralPath $tokenPath
    $plainToken = $null
    $retrievedToken = $null
    Write-Host 'Opening inbox. Type quit to exit and close this launcher''s tunnel.'
    & $python @pythonArgs $client '--config' $configPath shell
    $exitCode = $LASTEXITCODE
} catch {
    Write-Host ('Error: ' + $_.Exception.Message) -ForegroundColor Red
    $exitCode = 1
} finally {
    $env:MAILBRIDGE_TOKEN = $oldToken
    $plainToken = $null
    $retrievedToken = $null
    if ($null -ne $tunnel) {
        if (-not $tunnel.HasExited) { $tunnel.Kill(); $tunnel.WaitForExit() }
        $tunnel.Dispose()
    }
}
exit $exitCode
