param([string]$Root, [switch]$Check)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$entry = Join-Path $PSScriptRoot '../src/server.py'
$runtime = $env:AGENTBOARD_PYTHON
if (!$runtime) {
    $runtime = (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
}
if (!$runtime -or !(Test-Path -LiteralPath $runtime -PathType Leaf)) {
    throw 'Python not found. Set AGENTBOARD_PYTHON to the full path of Python 3.14.6 with Tk.'
}
$parameters = @('-B', '-X', 'utf8', $entry)
if ($Root) { $parameters += @('--root', $Root) }
if ($Check) { $parameters += '--check' }
& $runtime @parameters
exit $LASTEXITCODE
