# 在 Linux 上生成 Windows x64 安装包

使用完整仓库，在根目录运行。主机需要 Python 3.12 和 pip、Git、Go 1.25 或更高版本、7-Zip、MinGW-w64 x64 GCC 及 windres，以及 NSIS 3.09 或更新版本。Ubuntu 可用 `gcc-mingw-w64-x86-64-posix`、`binutils-mingw-w64-x86-64`、`nsis` 和 `nsis-common`。

```sh
python3 -IB windows/tests/test_windows_build.py
python3 -IB windows/tools/cross_build.py
package="CloudTV-Setup-$(cat VERSION)-x64.exe"
cd .tvcloud-build/windows
sha256sum -c "$package.sha256"
7z t "$package"
```

构建目录位于 `.tvcloud-build/windows`。首次运行下载并校验依赖，重新构建 `cross/CloudTV`，再生成安装包和校验文件。需要单独检查内容时，用 `--stage-only` 生成程序目录。之后可用 `--installer-only` 复核并打包该目录。如果修改了代码、依赖或播放器，请重新完整构建。默认使用 LZMA 压缩，限时构建可传入 `--fast` 改用 zlib，生成的安装包会更大。

## 运行时与依赖

- 使用 [CPython 3.12.10 的 Windows x64 嵌入式发行包](https://www.python.org/downloads/release/python-31210/)，先尝试华为云镜像。脚本按上游 Sigstore 记录的 SHA-256 核验 `deps/python-3.12.10-embed-amd64.zip`。启动器只加载应用自带的解释器，以隔离模式执行共享入口 `desktop/cloudtv/__main__.py`。
- [Windows x64 依赖锁](requirements-win-x64.lock) 固定了适用于 CPython 3.12 的 wheel 版本和哈希。优先使用清华镜像，缺包时可将 `CLOUDTV_PYPI_INDEX` 设为 `https://pypi.org/simple`。可预先填充 `deps/wheels`，所有文件仍会校验。打包时跳过仅在 Windows 本地构建时需要的工具。
- 播放器和 Vulkan 加载器用同一份 [准备脚本](tools/prepare-mpv.py) 和 [哈希清单](licenses/SOURCES.txt)。[PanSou](../desktop/pansou/build.py) 按仓库指定版本和补丁编译成 Windows x64 可执行文件。
- 安装器使用 [与 PowerShell 构建相同的 NSIS 脚本](installer/CloudTV.nsi)。卸载清单从本次安装的文件生成。安装器本身采用 NSIS 的 32 位启动程序，客户端、Python、Qt、播放器和 PanSou 均为 x64。

交叉构建不会在主机上运行 Windows 客户端。分发前仍应在目标 Windows 设备执行 [安装与播放验收](README.md#验证)，并检查签名及第三方授权。
