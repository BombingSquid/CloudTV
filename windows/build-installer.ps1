param(
    [ValidateSet('Debug', 'Release')][string]$Configuration = 'Release',
    [switch]$SkipPublish
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$project = Join-Path $root 'CloudTv.Desktop\CloudTv.Desktop.csproj'
$stage = Join-Path $root 'dist\CloudTv-win-x64'
$versionLine = Select-String -Path $project -Pattern '<Version>([^<]+)</Version>' | Select-Object -First 1
if (-not $versionLine) {
    throw '无法从 CloudTv.Desktop.csproj 读取 Version。'
}
$version = $versionLine.Matches[0].Groups[1].Value.Trim()

$dotnet = $env:CLOUDTV_DOTNET
if (-not $dotnet) {
    $localSdk = Join-Path $env:USERPROFILE '.dotnet10\dotnet.exe'
    if (Test-Path $localSdk) { $dotnet = $localSdk }
}
if (-not $dotnet) { $dotnet = (Get-Command dotnet -ErrorAction SilentlyContinue).Source }
if (-not $dotnet) { throw '找不到 .NET SDK（10.x）。' }

if (-not $SkipPublish) {
    if (Test-Path $stage) {
        Remove-Item $stage -Recurse -Force
    }
    & $dotnet publish $project -c $Configuration -p:Platform=x64 -r win-x64 --self-contained true -o $stage --nologo
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if (-not (Test-Path (Join-Path $stage 'CloudTv.exe'))) {
    throw "发布目录不存在或不完整：$stage。先去掉 -SkipPublish 重新发布。"
}

$makensis = Join-Path ${env:ProgramFiles(x86)} 'NSIS\makensis.exe'
if (-not (Test-Path $makensis)) {
    $cmd = Get-Command makensis.exe -ErrorAction SilentlyContinue
    if ($cmd) { $makensis = $cmd.Source }
}
if (-not $makensis) { throw '找不到 NSIS 的 makensis.exe（需 NSIS 3.x）。' }

$sizeKb = [math]::Ceiling((Get-ChildItem $stage -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
$outFile = Join-Path $root "dist\CloudTV-Setup-$version-x64.exe"
$nsi = Join-Path $root 'installer\CloudTV.nsi'
Push-Location (Join-Path $root 'installer')
try {
    & $makensis /INPUTCHARSET UTF8 "/DVERSION=$version" "/DSTAGE=$stage" "/DOUT_FILE=$outFile" "/DSTAGE_SIZE_KB=$sizeKb" $nsi
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
finally {
    Pop-Location
}

$hash = (Get-FileHash $outFile -Algorithm SHA256).Hash.ToLower()
"$hash  $(Split-Path $outFile -Leaf)" | Set-Content -LiteralPath "$outFile.sha256" -Encoding ascii
Write-Output "Installer: $outFile"
Write-Output "SHA256: $hash"
