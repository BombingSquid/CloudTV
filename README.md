<p align="center">
  <img src="android/overlay/res/mipmap-xxxhdpi/ic_launcher.png" width="96" alt="CloudTV">
</p>

<h1 align="center">CloudTV</h1>

<p align="center">从浏览片单到选源播放，在电视和手机上都能独立完成。</p>
<p align="center">
  <a href="https://github.com/BombingSquid/CloudTV/releases">下载 APK</a> ·
  <a href="https://github.com/Samuel5945/CloudTV/releases/latest">下载 Windows 版</a> ·
  <a href="android/README.md">电视版说明</a> ·
  <a href="android/mobile/README.md">手机版说明</a> ·
  <a href="LICENSE">GPL-3.0</a>
</p>

CloudTV 是一款面向 Android TV 和 Android 手机的影视浏览与播放应用。你可以先逛电影和剧集片单，按题材、年代或地区挑选，再从影片详情或某一集直接查找可用片源。

> **Windows 版**：`windows/` 里还有一个原生 Windows 客户端（WinUI 3 + mpv），支持 TMDB 实时发现 / 搜索、Torrentio / Knaben 磁力源、libtorrent 边下边播、夸克 / 百度网盘扫码登录与公开分享的解析 / 转存 / 播放、字幕、真全屏和历史续播。下载见 [Windows Release](https://github.com/Samuel5945/CloudTV/releases/latest)，详细说明见 [windows/README.md](windows/README.md)。

- **浏览选片**　查看横版剧照、海报和中文简介，收藏想看的作品，接着上次的进度看。
- **网盘与磁力选源**　按片名、年份和季集匹配候选，再结合分辨率、音轨与字幕等信息排序。选择网盘分享后，应用会在需要时自动转存到网盘的 `TVCloud` 目录。
- **播放与字幕**　使用内置播放器切换音轨和字幕、调整倍速或校准字幕时间，也可以交给外部播放器打开。

## 下载安装

打开 [最新版 Release](https://github.com/BombingSquid/CloudTV/releases/latest)，根据设备下载下表对应的 APK。文件名中还会标明版本号和处理器架构。

| 安装到 | 选择哪个 APK | 处理器架构 |
| --- | --- | --- |
| **电视版** · Android TV 或电视盒子 | `CloudTV-AndroidTV-*.apk` | ARM 32 位 |
| **手机版** · Android 手机 | `CloudTV-Mobile-*.apk` | ARM 64 位 |

两个版本均要求 Android 7.0 或更高版本，可独立安装和使用。电视或盒子需要支持 32 位 ARM 应用。`.sha256` 文件只用于校验下载是否完整。

### Windows 版

从 [Windows Release](https://github.com/Samuel5945/CloudTV/releases/latest) 下载 `CloudTV-Setup-0.7.0-x64.exe` 安装（Windows 10 1809+ x64，当前安装包未签名）。也可以下载 `CloudTV-win-x64.zip` 解压后直接运行 `CloudTv.exe`。这是自包含的 WinUI 3 应用，不需要另装 .NET；网盘登录在应用内「设置 → 网盘连接」扫码。详见 [windows/README.md](windows/README.md)。

![CloudTV for Windows](windows/artifacts/preview.jpg)

## 使用前请了解

使用网盘功能需要自行开通对应网盘会员并授权登录。阿里云盘原画播放使用第三方服务 `api.extscreen.com`。在设备上同意后，授权码和续期所需的刷新令牌会发送给该服务，授权范围包含账号基本信息和读取全部文件。详见[网盘连接与授权说明](android/README.md)。

本仓库不提供影视文件或网盘账号。请仅访问和播放你有权使用的内容。片源、元数据和字幕的可用性取决于第三方服务。

## 从源码构建

在 Linux 下按[构建与检查](android/README.md#构建与检查)准备 Android SDK、NDK、JDK、Gradle、Go 和 CMake，并安装 Git、Python 3。设置好 `ANDROID_HOME` 后，在仓库根目录运行以下命令。

```bash
# 电视版调试包
android/build-apk.sh

# 手机版调试包
android/build-apk.sh --mobile

# 选源、匹配和媒体代理测试
python3 android/tests/check.py
```

构建产物位于 `.tvcloud-build/artifacts/`。构建正式版时追加 `--release`，并按构建说明配置自己的签名。请勿提交签名私钥、口令或网盘凭据。

Windows 客户端需要 .NET 10 SDK（构建安装包还需要 NSIS 3）；在 `windows` 目录运行：

```powershell
pwsh .\build.ps1
pwsh .\build-installer.ps1
```

其余说明见 [windows/README.md](windows/README.md)。

## 源码与许可

CloudTV 基于 [TuvoraTV v1.20.2](https://github.com/paradox-kush/TuvoraTV/tree/57248d91541f6e277717be1f63c30f873b9228c5) 修改，按 [GNU GPL v3](LICENSE) 发布。2026 年 12 月 17 日公开的版本包含中文发现页、网盘与磁力选源、字幕校准和独立手机界面等改动。

仓库以补丁和新增源文件保存这些改动。[源码准备脚本](android/prepare-source.sh)获取固定版本并应用[电视版补丁](android/tvcloud.patch)，手机版还会应用[手机版补丁](android/mobile/mobile.patch)。可单独运行 `android/prepare-source.sh` 或 `android/prepare-source.sh --mobile` 生成完整工程。

搜索模块基于 [PanSou](https://github.com/fish2018/pansou/tree/221665fb2c9279f22af4684ea2d8c0c331eac1cc)，保留其 [MIT 许可](android/pansou/LICENSE)。OpenCC、Silero VAD 和拼音数据的许可见[第三方许可目录](android/overlay/assets/licenses/)。
