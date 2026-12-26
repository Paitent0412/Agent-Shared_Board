param([Parameter(Mandatory=$true)][string]$RunDirectory)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$tests=Join-Path $PSScriptRoot '../tests'
$work=[IO.Path]::GetFullPath((Join-Path (Get-Location) $RunDirectory))
$root=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../Workflow/工作记录/'))
if(!$work.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -or
   $work.Substring($root.Length) -notmatch '^(?:P0([1-5])[\\/]P0\1-T[1-5]|P06[\\/]P06-T[1-9][0-9]*)[\\/][^\\/]+[\\/]?$'){throw '请指定 P01 至 P06 下新运行的相对路径'}
if((python -V) -ne 'Python 3.14.6'){throw '仅验证 Python 3.14.6'}
$dest=Join-Path $work '临时环境'
[void][IO.Directory]::CreateDirectory($dest)
$before=$env:BOARD_TEST_TMP
try{
    $env:BOARD_TEST_TMP=$dest
    python -I -B -X utf8 -m unittest discover -v -s $tests
    if($LASTEXITCODE){throw '测试未通过'}
}finally{$env:BOARD_TEST_TMP=$before}
