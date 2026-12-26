param([Parameter(Mandatory=$true)][string]$RunDirectory,[switch]$CheckOnly)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false)
$tests=Join-Path $PSScriptRoot '../tests'
$work=[IO.Path]::GetFullPath((Join-Path (Get-Location) $RunDirectory))
$root=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../Workflow/工作记录/'))
if([IO.Path]::IsPathRooted($RunDirectory) -or $RunDirectory -match '(^|[\\/])\.\.([\\/]|$)|:' -or !$work.StartsWith($root,[StringComparison]::OrdinalIgnoreCase) -or
   $work.Substring($root.Length) -notmatch '^(?:P0([1-5])[\\/]P0\1-T[1-5]|(P0[6-9]|P1[0-5])[\\/]\2-T[1-9][0-9]*)[\\/][^\\/]+[\\/]?$'){throw '请指定 P01 至 P15 下新运行的相对路径'}
if((python -V) -ne 'Python 3.14.6'){throw '仅验证 Python 3.14.6'}
$dest=Join-Path $work '临时环境'
$part=$dest
while($part -and $part -ne (Split-Path $PSScriptRoot -Parent | Split-Path -Parent)){
    $item=Get-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
    if($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)){throw '运行目录不可使用链接或联接'}
    $part=Split-Path $part -Parent
}
if($CheckOnly){return}
[void][IO.Directory]::CreateDirectory($dest)
$before=$env:BOARD_TEST_TMP
try{
    $env:BOARD_TEST_TMP=$dest
    python -I -B -X utf8 -m unittest discover -v -s $tests
    if($LASTEXITCODE){throw '测试未通过'}
}finally{$env:BOARD_TEST_TMP=$before}
