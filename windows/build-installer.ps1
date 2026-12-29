#Requires -Version 7.0
param(
    [ValidateSet('Debug', 'Release')][string]$Configuration = 'Release',
    [switch]$SkipPublish
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not $IsWindows) { throw '请在 Windows x64 上生成安装程序。' }
$stage = Join-Path $root "dist\$Configuration\CloudTV"
$version = (Get-Content -LiteralPath (Join-Path $root '..\VERSION') -Raw).Trim()

$makensis = Join-Path ${env:ProgramFiles(x86)} 'NSIS\makensis.exe'
if (-not (Test-Path -LiteralPath $makensis -PathType Leaf)) {
    $makensis = (Get-Command makensis.exe -CommandType Application -ErrorAction SilentlyContinue).Source
}
if (-not $makensis) { throw '请先安装 NSIS 3.09 或更新版本。' }

if ($SkipPublish) {
    & (Join-Path $root 'tools\run-smoke.ps1') -Configuration $Configuration
} else {
    & (Join-Path $root 'build.ps1') -Configuration $Configuration
}

# Remove only the files that this installer ships. Leave unrelated files in place.
$manifest = Join-Path $root "dist\$Configuration\uninstall-files.nsh"
$removeLines = foreach ($item in (Get-ChildItem -LiteralPath $stage -Recurse -Force | Sort-Object FullName -Descending)) {
    $relative = [IO.Path]::GetRelativePath($stage, $item.FullName).Replace('$', '$$')
    $command = if ($item.PSIsContainer) { 'RMDir' } else { 'Delete' }
    '{0} "$INSTDIR\{1}"' -f $command, $relative
}
Set-Content -LiteralPath $manifest -Value $removeLines -Encoding utf8BOM

$sizeKb = [math]::Ceiling((Get-ChildItem $stage -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
$suffix = if ($Configuration -eq 'Debug') { '-debug' } else { '' }
$outFile = Join-Path $root "dist\CloudTV-Setup-$version-x64$suffix.exe"
$nsi = Join-Path $root 'installer\CloudTV.nsi'
Push-Location (Join-Path $root 'installer')
try {
    & $makensis /INPUTCHARSET UTF8 "/DVERSION=$version" "/DSTAGE=$stage" "/DREMOVE_FILES=$manifest" "/DOUT_FILE=$outFile" "/DSTAGE_SIZE_KB=$sizeKb" $nsi
    if ($LASTEXITCODE -ne 0) { throw 'NSIS 生成安装程序失败。' }
}
finally {
    Pop-Location
}

$hash = (Get-FileHash $outFile -Algorithm SHA256).Hash.ToLower()
"$hash  $(Split-Path $outFile -Leaf)" | Set-Content -LiteralPath "$outFile.sha256" -Encoding ascii
Write-Output "Installer: $outFile"
Write-Output "SHA256: $hash"
