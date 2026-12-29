#Requires -Version 7.0
param([ValidateSet('Debug', 'Release')][string]$Configuration = 'Debug')

$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot "..\..\.tvcloud-build\windows\$Configuration\venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw '缺少该配置的构建环境，请先运行 build.ps1。'
}
& $python -I (Join-Path $PSScriptRoot 'freeze.py') $Configuration --verify
if ($LASTEXITCODE -ne 0) { throw 'Windows 发布目录检查失败。' }
