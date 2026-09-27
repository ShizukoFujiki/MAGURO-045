# Pass all arguments through to the portable terminal client.
$ErrorActionPreference = 'Stop'
$client = Join-Path $PSScriptRoot 'mailbridge.py'
if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 $client @args
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python $client @args
} else {
    throw 'Python 3.9 or newer is required. Install Python, then reopen PowerShell.'
}
exit $LASTEXITCODE
