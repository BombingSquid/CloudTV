<p align="center">
  <img src="android/overlay/res/mipmap-xxxhdpi/ic_launcher.png" width="96" alt="CloudTV">
</p>

<h1 align="center">CloudTV</h1>

<p align="center">在电视、手机和电脑上浏览片单、查找片源、播放和续看。</p>
<p align="center">
  <a href="https://github.com/BombingSquid/CloudTV/releases/latest">下载安装包</a> ·
  <a href="android/README.md">电视版</a> ·
  <a href="android/mobile/README.md">手机版</a> ·
  <a href="desktop/README.md">电脑测试版</a> ·
  <a href="LICENSE">GPL-3.0</a>
</p>

CloudTV 可以按题材、年代、地区和评分筛选电影与剧集，从影片详情或具体一集查找片源。各端均可独立运行，无需部署网页服务。

## 下载安装

打开 [GitHub Releases](https://github.com/BombingSquid/CloudTV/releases)，按设备选择一个安装包。文件名中的 `*` 代表版本号。

| 设备 | 文件 | 要求 |
| --- | --- | --- |
| Android TV、电视盒子 | `CloudTV-AndroidTV-*-armeabi-v7a.apk` | Android 7.0 及以上，支持 32 位 ARM 应用 |
| Android 手机 | `CloudTV-Mobile-*-arm64-v8a.apk` | Android 7.0 及以上，ARM64 |
| **Windows 测试版** | `CloudTV-Setup-*-x64.exe` | Windows 10 1809 及以上，x64 |
| **Mac 测试版 · Apple 芯片** | `CloudTV-macOS-*-arm64.dmg` | macOS 15 及以上 |
| **Mac 测试版 · Intel** | `CloudTV-macOS-*-x86_64.dmg` | macOS 15 及以上 |

**电脑版目前处于测试阶段。** Windows 安装程序没有发布者签名，Mac 应用仅带临时签名，未通过 Apple 公证。系统可能提示或阻止安装。请从本仓库的发布页获取文件，使用 `SHA256SUMS` 或对应的 `.sha256` 核对完整性。

## 主要功能

- **片源与网盘**　按片名、年份和季集匹配候选。可以指定默认网盘、隐藏其他网盘，也可以在选源时临时展开。
- **播放与字幕**　支持切换音轨、调整倍速、选择本地字幕和校准字幕时间。
- **本机下载**　下载前检查存储和授权状态，可继续中断的下载，完成后可在本机播放。
- **电脑操作**　Windows 和 Mac 共用界面，支持鼠标操作和键盘导航。在“设置 → 快捷键”中查看或修改按键。

## 使用前请了解

网盘功能需要自行登录并具备相应权限，部分操作需要会员。选择网盘分享时，应用可能将文件转存到该网盘的 `TVCloud` 目录。阿里云盘原画播放使用第三方服务 `api.extscreen.com`。在设备上同意后，授权码和续期所需的刷新令牌会发送给该服务，授权范围包含账号基本信息和读取全部文件。请先阅读[网盘连接与授权说明](android/README.md)及[电脑版权限说明](desktop/README.md#授权与边界)。

磁力播放会与其他节点交换数据并可能占用上传带宽。CloudTV 不提供影视文件或网盘账号。请仅访问和播放你有权使用的内容。片源、元数据和字幕的可用性取决于第三方服务。

## 从源码构建

四个平台共用仓库根目录的 [VERSION](VERSION)。请下载完整源码，保留目录结构和[匹配模型的原始文件格式](.gitattributes)。

- [Android TV 构建与检查](android/README.md#构建与检查) · [手机端说明](android/mobile/README.md)
- [Windows 构建与验收](windows/README.md) · [Windows 交叉构建](windows/CROSS_BUILD.md)
- [macOS 构建与验收](macos/README.md) · [桌面共用实现与测试](desktop/README.md)

配置好 Android SDK、NDK、JDK、Gradle、Go 和 CMake 后，在 Linux 仓库根目录运行以下命令。

```bash
# 电视版调试包
android/build-apk.sh

# 手机版调试包
android/build-apk.sh --mobile

# 选源、匹配和媒体代理测试
python3 android/tests/check.py
```

构建产物位于 `.tvcloud-build/artifacts/`。构建正式版时追加 `--release`，按构建说明配置自己的签名。请勿提交签名私钥、口令或网盘凭据。

## 源码、贡献和许可

CloudTV 基于 [TuvoraTV v1.20.2](https://github.com/paradox-kush/TuvoraTV/tree/57248d91541f6e277717be1f63c30f873b9228c5) 修改，按 [GNU GPL v3](LICENSE) 发布。安卓端包含中文发现页、网盘与磁力选源、字幕校准及独立手机界面。[源码准备脚本](android/prepare-source.sh)获取固定版本并应用[电视版补丁](android/tvcloud.patch)，手机版还会应用[手机版补丁](android/mobile/mobile.patch)。

感谢 [@Samuel5945](https://github.com/Samuel5945) 在 [PR #1](https://github.com/BombingSquid/CloudTV/pull/1) 中贡献的 Windows 客户端。Windows 版沿用了该贡献中的安装程序和图标，现与 macOS 共用 [Qt 桌面入口](desktop/cloudtv/__main__.py)。

搜索模块基于 [PanSou](https://github.com/fish2018/pansou/tree/221665fb2c9279f22af4684ea2d8c0c331eac1cc)，保留其 [MIT 许可](android/pansou/LICENSE)。OpenCC、Silero VAD 和拼音数据的许可见[第三方许可目录](android/overlay/assets/licenses/)。另见 [Windows 组件来源](windows/licenses/SOURCES.txt)与 [macOS 播放组件来源](macos/SOURCES.txt)。
