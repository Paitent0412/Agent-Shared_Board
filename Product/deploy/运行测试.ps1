param([Parameter(Mandatory=$true)][string]$RunDirectory)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$tests=Join-Path $PSScriptRoot '../tests'
$work=[IO.Path]::GetFullPath((Join-Path (Get-Location) $RunDirectory))
$root=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../Workflow/工作记录/P01/'))
if(!$work.StartsWith($root,[StringComparison]::OrdinalIgnoreCase)){throw '请指定 P01 下新运行的相对路径'}
$dest=Join-Path $work '临时环境'
[void][IO.Directory]::CreateDirectory($dest)
$before=$env:BOARD_TEST_TMP
try{
    $env:BOARD_TEST_TMP=$dest
    python -I -B -X utf8 -m unittest discover -v -s $tests
    if($LASTEXITCODE){throw '测试未通过'}
}finally{$env:BOARD_TEST_TMP=$before}
