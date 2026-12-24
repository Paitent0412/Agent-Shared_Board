param([string]$Root)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$entry=Join-Path $PSScriptRoot '../src/server.py'
if($Root){python -B -X utf8 $entry --root $Root}else{python -B -X utf8 $entry}
exit $LASTEXITCODE
