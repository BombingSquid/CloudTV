#Requires -Version 7.0
param([Parameter(Mandatory)][string]$Work)

$ErrorActionPreference = 'Stop'
$windows = Split-Path -Parent $PSScriptRoot
$repo = Split-Path -Parent $windows
$venv = Join-Path $Work 'venv'
$python = Join-Path $venv 'Scripts\python.exe'
$bin = Join-Path $Work 'bin'

$launcher = $env:CLOUDTV_PYTHON
$options = @()
if (-not $launcher) {
    if (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue) {
        $launcher = 'py.exe'
        $options = @('-3.12')
    } else {
        $launcher = 'python.exe'
    }
}
& $launcher @options -I -c "import sys,sysconfig; sys.exit(0 if sys.version_info[:2] == (3,12) and sysconfig.get_platform() == 'win-amd64' else 1)"
if ($LASTEXITCODE -ne 0) { throw '需要 Windows x64 CPython 3.12，可用 CLOUDTV_PYTHON 指向 python.exe。' }
& $launcher @options -I -m venv --clear $venv
if ($LASTEXITCODE -ne 0) { throw '创建独立 Python 环境失败。' }

$index = @('--index-url', 'https://pypi.tuna.tsinghua.edu.cn/simple')
if ($env:CLOUDTV_WHEELHOUSE) {
    $index = @('--no-index', '--find-links', $env:CLOUDTV_WHEELHOUSE)
} elseif ($env:CLOUDTV_PYPI_INDEX) {
    $index = @('--index-url', $env:CLOUDTV_PYPI_INDEX)
}
$pip = @('-I', '-m', 'pip', '--isolated', '--disable-pip-version-check')
& $python @pip install @index --require-hashes --only-binary :all: -r (Join-Path $windows 'requirements-win-x64.lock')
if ($LASTEXITCODE -ne 0) { throw '依赖校验或安装失败，请检查镜像或 CLOUDTV_WHEELHOUSE 中的锁定版本。' }
# No network or writes. A new dependency in the shared desktop must update the Windows lock.
& $python @pip install --dry-run --no-index -r (Join-Path $repo 'desktop\requirements-build.txt')
if ($LASTEXITCODE -ne 0) { throw 'Windows 锁文件与桌面依赖不一致。' }
& $python @pip check
if ($LASTEXITCODE -ne 0) { throw 'Python 依赖不完整。' }

& $python -I (Join-Path $PSScriptRoot 'prepare-mpv.py') $bin
if ($LASTEXITCODE -ne 0) { throw '播放器运行库校验失败。' }
& $python -I -B (Join-Path $windows 'tests\check_runtime.py') $bin
if ($LASTEXITCODE -ne 0) { throw 'Windows 桌面依赖加载或 DPAPI 自检失败。' }
& $python -I (Join-Path $repo 'desktop\pansou\build.py') --output (Join-Path $bin 'pansou.exe')
if ($LASTEXITCODE -ne 0) { throw 'PanSou 构建失败。' }
