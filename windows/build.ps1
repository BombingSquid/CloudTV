param(
    [ValidateSet('Debug', 'Release')][string]$Configuration = 'Debug',
    [switch]$Run
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$project = Join-Path $root 'CloudTv.Desktop\CloudTv.Desktop.csproj'

$dotnet = $env:CLOUDTV_DOTNET
if (-not $dotnet) {
    $localSdk = Join-Path $env:USERPROFILE '.dotnet10\dotnet.exe'
    if (Test-Path $localSdk) {
        $dotnet = $localSdk
    }
}
if (-not $dotnet) {
    $command = Get-Command dotnet -ErrorAction SilentlyContinue
    if ($command) {
        $dotnet = $command.Source
    }
}
if (-not $dotnet) {
    throw '找不到 .NET SDK。请安装 .NET 10 SDK，或设置 CLOUDTV_DOTNET 指向 dotnet.exe。'
}

$sdks = & $dotnet --list-sdks
if (-not ($sdks -match '^10\.')) {
    throw "需要 .NET 10 SDK（当前 $dotnet 未找到 10.x SDK）。可用 CLOUDTV_DOTNET 指定。"
}

& $dotnet build $project -c $Configuration -p:Platform=x64 --nologo
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

$exe = Join-Path $root "CloudTv.Desktop\bin\x64\$Configuration\net10.0-windows10.0.19041.0\win-x64\CloudTv.exe"
Write-Output "Built: $exe"
if ($Run) {
    Start-Process -FilePath $exe
}
