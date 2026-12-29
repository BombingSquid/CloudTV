# CloudTV for Windows

Windows 和 macOS 共用 [桌面入口](../desktop/cloudtv/__main__.py)、[界面](../desktop/ui) 和 libmpv 内嵌播放器。面向 Windows 10 1809 及以上的 x64 设备，系统要求参考 [Qt 6.9 支持的平台](https://doc.qt.io/archives/qt-6.9/supported-platforms.html)。首次发布前仍需完成文末的 Windows 真机验收。

[Samuel5945 的 PR #1](https://github.com/BombingSquid/CloudTV/pull/1) 提供了 Windows 社区实现。这里沿用了其安装程序、图标及构建命令，并保留了基于提交 `994a718` 调整的 [WinUI 源码](CloudTv.Desktop) 和 [原项目测试](tests/ArchitectureTests)。下列命令仅构建共享 Qt 客户端。

## 安装与使用

安装程序默认写入 `%LOCALAPPDATA%\Programs\CloudTV`，仅对当前 Windows 用户生效。使用免安装目录时，请完整保留 CloudTV.exe 和旁边的 `_internal` 目录。程序自带 Qt WebEngine、播放器和 PanSou，不需要另外安装 Python、WebView2 或外部 mpv。使用外部播放功能时需要另行安装对应播放器。

播放时可通过字幕菜单选择本地字幕。保存在本机的网盘登录信息由 Windows 当前用户的 DPAPI 保护。应用资料保存在 `%LOCALAPPDATA%\CloudTV\desktop`。登录、查询片源及播放会访问对应服务，磁力播放会与其他节点交换数据。请只使用有权访问的内容。

安装、更新或卸载前请退出正在运行的 CloudTV。卸载会移除程序文件和快捷方式，保留本机资料与下载文件。共享电脑上请先在应用内断开账号连接，如需删除资料，先备份所需数据再手动清理上述资料目录。

## 从源码构建

在完整仓库的 windows 目录使用 PowerShell 7。需要 CPython 3.12 x64、Git、Go 1.25 或更高版本和 7-Zip。安装程序另需 NSIS 3.09 或更新版本。

```powershell
# 创建独立环境，安装锁定依赖，校验播放器并编译共用搜索工具
.\build.ps1 -Configuration Release -PrepareOnly

# 生成带控制台的调试版本并启动
.\build.ps1 -Configuration Debug -Run

# 生成并检查正式版本
.\build.ps1 -Configuration Release

# 从检查通过的正式版本生成安装程序，省略 -SkipPublish 会先重新构建
.\build-installer.ps1 -Configuration Release -SkipPublish
```

工作区在仓库根的 `.tvcloud-build\windows\<配置>`。正式应用位于 `dist\Release\CloudTV\CloudTV.exe`，安装程序及校验文件为 `dist\CloudTV-Setup-<版本>-x64.exe` 和同名 .sha256 文件。客户端、系统元数据和安装程序的版本均取自仓库根目录的 `VERSION`。互联网分发前需另行核对签名与许可。

## 依赖与复核

- 可设置 `CLOUDTV_PYTHON` 指向 CPython 3.12 x64 的 python.exe。构建脚本优先使用清华 PyPI 镜像，按 [Windows 锁文件](requirements-win-x64.lock) 逐包校验 wheel 的 SHA-256。镜像缺包时可设置 `CLOUDTV_PYPI_INDEX` 为 https://pypi.org/simple 或将 `CLOUDTV_WHEELHOUSE` 指向本地 wheel 目录。构建会离线核对 [共享依赖](../desktop/requirements-build.txt) 并执行 pip check。升级时请同步更新 Windows x64 的完整依赖树和 wheel 哈希。
- [共用 PanSou 构建器](../desktop/pansou/build.py) 使用 [固定版本](../android/pansou/REVISION) 和项目补丁。首次构建需要取得对应 Git 源码和 Go 依赖。
- 与电视版共用 [v6.13 片源匹配模型](../android/overlay/assets/tvcloud-matcher)。NumPy 2.2.6 和 ONNX Runtime 1.22.1 在本机 CPU 上复核候选片源。客户端会按照[校验清单](../android/overlay/assets/tvcloud-matcher/verification.json)检查模型、脚本、读音表和许可文件的原始字节，请保留仓库 [.gitattributes](../.gitattributes) 指定的换行格式。
- [播放器准备脚本](tools/prepare-mpv.py) 只从 [shinchiro 的 20261210 开发包](https://github.com/shinchiro/mpv-winbuild-cmake/releases/tag/20261210) 提取 `libmpv-2.dll`。该库会加载 `vulkan-1.dll`，因此也随程序提供 [LunarG 1.4.370.0 的 x64 加载器](https://sdk.lunarg.com/sdk/download/1.4.370.0/windows/VulkanRT-X64-1.4.370.0-Components.zip)。两份归档及提取文件均校验 SHA-256。可用 `CLOUDTV_MPV_ARCHIVE` 和 `CLOUDTV_VULKAN_ARCHIVE` 分别指定本地 7z 和 zip 文件，版本与哈希见 [来源清单](licenses/SOURCES.txt)。不会向系统目录安装驱动。
- 项目许可见 [GPL-3](licenses/LICENSE)。第三方说明随客户端保存在 `_internal\licenses`，Lucide 图标许可保存在 `_internal\desktop\ui`。公开发布前请核对对应源码、构建脚本及第三方组件的再分发要求。

## 验证

```powershell
# 离线检查构建参数、损坏归档、旧目录误用和安装互斥
py -3.12 -I tests\test_windows_build.py

# 复查已生成的发布目录，不启动程序或访问在线内容
.\tools\run-smoke.ps1 -Configuration Release
```

准备阶段会在 Windows 上加载桌面入口依赖和指定的 libmpv，检查 libtorrent，用一条本地测试记录运行模型推理，并用临时数据验证 DPAPI 加解密。自检不打开窗口，不访问网盘或在线内容。

发布目录检查覆盖 Qt WebEngine 子进程、中文语言包、平台插件、网页依赖、证书、凭据组件、libtorrent、播放器校验值和程序架构。构建脚本还会核对 ONNX Runtime 和 NumPy 所需的动态库，并逐字节比对模型及匹配脚本。

Windows 真机验收要点

1. 用普通账户安装，检查中文路径、桌面和开始菜单入口。在没有单独安装 Python 和 mpv 的设备上启动，确认首页可用。重复启动和运行中升级应有提示。
2. 以有权访问的文件验证首帧、拖动、暂停、全屏、切集、本地字幕和退出。检查网盘扫码取消、授权、播放、重启续播、退出登录及本机下载。
3. 退出后检查 QtWebEngineProcess 和 PanSou 子进程已结束。执行升级与卸载，确认程序文件移除，并保留用户资料、下载以及安装目录中用户创建的其他文件。
