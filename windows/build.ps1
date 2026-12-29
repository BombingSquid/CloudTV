#Requires -Version 7.0
param(
    [ValidateSet('Debug', 'Release')][string]$Configuration = 'Debug',
    [switch]$Run,
    [switch]$PrepareOnly
)

$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw '请在 Windows x64 上构建 Windows 客户端。' }
if ($Run -and $PrepareOnly) { throw '-Run 和 -PrepareOnly 不能同时使用。' }

$work = Join-Path $PSScriptRoot "..\.tvcloud-build\windows\$Configuration"
& (Join-Path $PSScriptRoot 'tools\prepare-runtime.ps1') -Work $work
if ($PrepareOnly) { return }

$python = Join-Path $work 'venv\Scripts\python.exe'
& $python -I (Join-Path $PSScriptRoot 'tools\freeze.py') $Configuration
if ($LASTEXITCODE -ne 0) { throw '生成 Windows 桌面客户端失败。' }

$exe = Join-Path $PSScriptRoot "dist\$Configuration\CloudTV\CloudTV.exe"
Write-Host "已生成 $exe"
if ($Run) { Start-Process -FilePath $exe }
