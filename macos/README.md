# CloudTV for macOS 0.7.1

[桌面客户端](../desktop/README.md)与 Windows 版共用界面和内嵌播放器。应用支持 macOS 15 及以上。Apple 芯片选 arm64 安装包，Intel 选 x86_64，打开镜像后把 CloudTV 拖入“应用程序”。本地测试包仅有临时签名，没有开发者签名或公证，首次打开可能被系统拦截。

## 从源码运行

在仓库根目录使用终端，开发机需已安装当前架构的 CPython 3.12、Git、Go 1.25 和 mpv。使用 Homebrew 时可执行 `brew install mpv`。Python 依赖优先使用清华镜像。

```sh
python3.12 -m venv .tvcloud-build/macos/venv
source .tvcloud-build/macos/venv/bin/activate
python -m pip install --only-binary :all: -i https://pypi.tuna.tsinghua.edu.cn/simple -r desktop/requirements-build.txt
python -m pip check
python desktop/pansou/build.py --output .tvcloud-build/desktop/pansou
PYTHONPATH=desktop python -m cloudtv
```

默认查找 `/opt/homebrew/lib` 和 `/usr/local/lib` 下的 libmpv。其他路径可设置 `CLOUDTV_LIBMPV` 指向对应的 `libmpv.dylib`。

## 构建应用

在同一个虚拟环境执行以下命令。

```sh
PYTHON="$(command -v python)" bash macos/build.sh
open .tvcloud-build/macos/dist/CloudTV.app
```

脚本将共享页面、图标、片单、片源匹配模型、PanSou、libmpv 和 Qt WebEngine 放入同架构的 .app，检查入口与关键资源。外部网络播放仍需本机另装 mpv。分发前需在 Mac 上复核动态库、依赖许可、代码签名和公证。当前构建脚本没有使用开发者签名或提交公证。

## Linux 交叉构建

[打包脚本](cross/build.py)使用独立的 macOS CPython 和 [Mach-O 启动器](cross/launcher.c)，读取 `desktop/cloudtv` 的版本和入口。每次打包会按相应架构的 `.sha256` 清单校验 wheel，保留 Qt WebEngine 的子进程、资源和框架符号链接。

本机工具和下载缓存位于仓库的 `.tvcloud-build/mac-cross/`，不包含在源码内。下列命令要求该目录已准备好。

- `deps/<架构>/python` 使用 python-build-standalone 20260901 的 CPython 3.12.14 install_only，`wheels` 同级存放清单内的原始文件。
- `mpv/<架构>` 存放 [IINA 1.5.2](https://github.com/iina/iina/releases/tag/v1.5.2) 的 libmpv 0.41.0 及依赖。用 LLVM 20 分离架构，给 libmpv 加入 `@loader_path`，保留从 libmpv.dylib 指向 libmpv.2.dylib 的相对链接。来源与许可放在 `mpv/licenses`。
- `compiler` 包含 Zig 0.14.1 和主机端 Pillow 11.3.0，`tools/rcodesign` 使用 apple-codesign 0.29.0。镜像工具位于 `dmg`，使用 libdmg-hfsplus、hfsprogs 和 dmg2img。

在仓库根目录执行以下命令，按需将 `arch` 设为 `x86_64`。构建会覆盖该架构的本地临时应用。

```sh
set -eu
arch=arm64
build="$PWD/.tvcloud-build/mac-cross"
export ZIG="$build/compiler/ziglang/zig"
export PYTHONPATH="$build/compiler"
goarch="$arch"
if [ "$arch" = x86_64 ]; then goarch=amd64; fi
GOOS=darwin GOARCH="$goarch" python3 desktop/pansou/build.py --output "$build/index/$goarch/pansou"
python3.13 macos/cross/build.py "$arch"
app="$build/$arch/CloudTV.app"
python3.13 "$build/tools/check_macho.py" "$app" "$arch"
python3 "$build/tools/check_adhoc.py" "$app"
version="$(cat VERSION)"
python3 "$build/dmg/make_dmg.py" "$app" "$build/CloudTV-macOS-$version-$arch.dmg"
```

## 数据和真机验收

本机资料通常保存在 `~/Library/Application Support/CloudTV/desktop`。勾选「记住登录」后，网盘凭据由当前资料的钥匙串密钥保护。断开连接会清理对应的凭据文件。下载目录默认位于 `~/Movies/CloudTV`，可在设置中更改。

1. 从 Finder 启动，确认无需依赖终端 PATH。检查首次加载、Retina 缩放、中文输入、触控板滚动、⌘ 组合键、退出和重新打开。
2. 在 Apple 芯片和 Intel Mac 上分别检查视频首帧、暂停、跳转、声音、字幕与全屏切换。用本地文件验证系统文件选择器和外部打开。
3. 用获准的测试账号分别验证扫码、取消、阿里原画二次授权、钥匙串弹窗、资料隔离、记住登录、重开和注销。
4. 用获准的资源验证查源、转存确认、连续播放、换集、修改下载路径和重启续传。

Linux 环境可检查包内依赖、代码页及资源摘要，并回读镜像逐项核对内容、权限与链接。在目标机器上还需运行 `codesign --verify --deep --strict --verbose=2 /Applications/CloudTV.app` 并完成上述验收。
