# CloudTV for Windows · 0.7.0

真正可用的 Windows 客户端。`0.1.0` 的演示片源已经换成 **真实的 TMDB 中文元数据搜索、真实的免费磁力搜索、真实的 P2P 边下边播和嵌入的 mpv 播放内核**；`0.3.0` 加了片源来源管理和字幕 / 音轨控制；`0.4.0` 加了 PanSou 公开网盘分享搜索（夸克网盘 / 百度网盘）和每个网盘的独立开关；`0.5.0` 可以在网盘分享上「查看文件」，匿名解析夸克的实际视频文件列表；`0.6.0` 加了夸克 / 百度网盘的内嵌 WebView2 扫码登录窗口，登录会话 cookie 保存本机，并可在播放页搜索 OpenSubtitles 在线字幕；`0.7.0` 把夸克分享文件的真实「转存 → 获取下载地址 → 本机 Range 中转 → mpv 播放」接进界面。

下载：**[Windows 版 0.7.0 安装包](https://github.com/Samuel5945/CloudTV/releases/latest)**（`CloudTV-Setup-0.7.0-x64.exe`，或 `CloudTV-win-x64.zip` 免安装）。

![CloudTV for Windows 0.7.0 预览](artifacts/preview.jpg)

## 0.7.0 已经可用

- **真实元数据**：在线搜索使用 TMDB 中文 addon（`tmdb.elfhosted.com/zh`），详情用 Cinemeta 补英文原名与演职员；点开在线结果会加载中文海报、简介、评分和类型。在线看过的条目会缓存到本机，收藏 / 历史离线也能解析。
- **实时发现 / 搜索**：发现页不再显示本地精选测试片单，改为实时加载 TMDB 热门电影 / 热门剧集（各 20 条，含 2026 新片）；搜索页支持类型（全部 / 电影 / 剧集）、题材、年份、榜单（热门 / 本周趋势 / 今日趋势 / 最新上线）筛选，空查询直接浏览实时片库，搜索结果也来自 TMDB 在线片库。
- **真实片源**：每部影片 / 每集同时查询 **Torrentio** 与 **Knaben** 两个公开索引，按片名 / 年份 / `SxxExx` 过滤、按 info hash 去重，解析分辨率、HDR/DV、REMUX、编码、音轨等标签，显示真实大小与做种数。默认「做种数优先」，也可切「画质优先」；每次最多展示 24 条候选。
- **来源管理**：设置 →「片源搜索来源」可以独立关闭 Torrentio / Knaben；关闭后详情页查源不会再请求对应索引，结果只剩另一个来源。夸克网盘 / 百度网盘的公开分享在「网盘分享」区单独搜索，不会被当成可直接播放的磁力来源。
- **网盘分享搜索**：详情页「搜索网盘分享」调用 PanSou Windows sidecar 和 PanSou 公共站 Baidu API，按 URL 去重合并。每条分享只有一个「播放」按钮：点击后自动解析文件，按剧集 SxxEyy 或电影最大文件选片，并直接转存 + 获取地址 + 播放；解析出的文件列表仍显示在下方，可以改选。（uzVideo 欧歌源会弹 WebView2 窗口且已被 Cloudflare 520 拦截，已从搜索流程中移除。）
- **手动导入分享链接**：详情页「网盘分享」下可以直接粘贴夸克 / 百度分享链接（可带 pwd= 或文字「提取码:xxxx」），点「解析分享」后自动选片并转存播放，文件列表仍可改选。

- **分享文件解析**：点「播放」或手动导入后，夸克走网页版匿名分享接口，百度用已保存的登录会话；两者都会递归展开目录并筛选大于 5MB 的视频。百度支持提取码验证。
- **夸克网盘转存并播放**：解析出夸克分享视频后，点「转存并播放」会用本机保存的登录会话在 `TVCloud/<shareId>/` 下创建目录并转存该文件（已转存过会复用），通过夸克账号 API 获取下载地址，再由 `HttpRangeStream` 从 CDN 按 Range 读取，经本机 `RangeHttpServer` 转给 mpv。HTTP 请求的 Cookie / Referer 只在 .NET 侧使用，mpv 只读本机 127.0.0.1 流。播放页显示时长、进度、暂停、字幕、音轨都能用。百度网盘的转存和 dlink 播放也已接通。
- **夸克 / 百度登录**：设置 →「网盘连接」里，夸克网盘 / 百度网盘的「扫码登录」会打开内嵌 WebView2 登录窗（pan.quark.cn / pan.baidu.com）。在网页里用 App 扫码登录后，会自动检测登录、保存会话 cookie 并关闭窗口。会话写入本机 `cloud-session.json`；可以「重新登录」或「断开」。夸克 / 百度的登录、转存与内置播放均已接通。
- **真实播放**：磁力引擎是 **libtorrent 2.x**（通过 NuGet 包 `TorrentSharp.Wrap 4.1.1` 的 .NET 封装）：取得元数据后只对选中的视频文件设优先级，用 `TorrentManager.OpenFileStream`（内部按 piece deadline 调优先级）读取；应用内置的 `RangeHttpServer` 在 `127.0.0.1` 上提供带随机令牌的 HTTP Range 流，**mpv 通过 `--wid` 嵌在播放页的视频区域**里。不是预告片，也不是模拟进度。之前的 MonoTorrent 引擎在同一种子同网络下只有 0.1–0.25 MB/s，已整体替换；旧版留下的 `torrents` 缓存和 libtorrent 不兼容，升级后请在设置里清理一次缓存。
- **播放界面**：窗口内：播放 / 暂停、可拖动的进度条、时间显示、速度、音量、音轨 / 字幕选择、结束重播；加载阶段会显示「获取种子元数据 → 选择视频文件 → 启动播放器 → 缓冲画面」以及连接数、下载速度、缓存进度。右上角有「全屏」按钮或按 F11：进入全屏后收起应用外壳与播放页全部控制行，视频铺满整屏；移动鼠标会临时呼出标题 / 进度 / 片源控制行，3 秒不动会再次隐藏；按 Esc / F11 或双击视频退出全屏。播放页快捷键：Space 播放/暂停、←/→ 后退/前进 5 秒；视频区域单击暂停/继续、双击切换全屏。mpv 以禁用输入的渲染子窗口嵌入，鼠标与键盘始终由 XAML 控制。失败时有「重试」和「换一个片源」。同一影片 / 集数再次播放时，若上次进度超过 15 秒且未接近结尾，会自动从上次位置续播。
- **字幕 / 音轨**：播放页右上角「字幕 / 音轨」可以选择内封字幕轨道或关闭字幕，可以切换音轨；可以加载外挂 `.srt / .ass / .ssa / .vtt`，用「提前 / 延后 0.1 秒」调整 `sub-delay` 并归零；如果 mpv 没有默认选中字幕且有中文轨道，会尝试自动选中。还可以搜索 OpenSubtitles 在线字幕（中文优先），选择后下载并加载到 mpv。 另有「播放速度」0.75× / 1.0× / 1.25× / 1.5× / 2.0×，通过 mpv 的 speed 属性生效；「音量」滑块 0–100，通过 mpv 的 volume 属性生效。播放速度和音量会记住上次选择，下一次播放自动恢复。 加载外挂/在线字幕并选中后，可点「自动对齐字幕（音频）」：用内置 mpv 导出前 10 分钟 8 kHz 单声道音频，基于 RMS 语音活动与字幕时间轴的相关性求最佳全局偏移（±300 秒内）并写入 sub-delay；匹配度低于 2% 时不应用。只支持外挂/在线字幕；这是全局平移，不是逐行波形对齐。
- **剧集**：详情页选季 / 选集后重新查源（本地片单的剧集有准确季数，在线剧集默认 1–10 季 × 1–30 集）。Torrentio 的季包也能在获取元数据后按 `SxxExx` 找到对应视频文件。
- **设置**：自动播放、硬件解码（`mpv --hwdec=auto-safe` / `--hwdec=no`，下一部片源生效）、Torrentio / Knaben / 夸克网盘分享 / 百度网盘分享开关会真实生效；设置里的「自动匹配字幕」已生效：播放开始后没有中文字幕时会自动搜索 OpenSubtitles 并加载一条中文字幕（多个中文候选时按与当前视频文件名的词元重合度排序）（不是波形对齐）；若在线字幕带 FPS 元数据且与视频帧率相差超过 1%，会用 mpv 的 sub-speed 自动缩放字幕时间。网盘连接页面可以为夸克 / 百度打开扫码登录。设置页底部的「缓存与存储」会统计 torrents / pansou-cache / .engine 的占用，并可一键清理缓存，不删除登录会话、收藏、历史和设置。 详情页右上角有「优先：磁力优先 / 网盘优先」切换，会交换网盘分享区和磁力片源区的上下顺序并保存在本机；选「网盘优先」时进入详情页会自动触发网盘分享搜索（PanSou），不再自动搜索磁力，切回「磁力优先」则自动搜索 Torrentio / Knaben。
- **收藏 / 历史**：本地持久化。历史记录保存片源标签、大小、季集和播放进度（约每 4 秒落盘）；网盘播放还会记录分享 URL / 提取码与文件标识，历史页点「继续观看」会直接用已保存的登录会话重新解析这个网盘文件（已转存则复用），不用再搜 PanSou；升级前只存了 `quark-<fid>` / `baidu-<fs_id>` 的旧记录也会从 TVCloud / CloudTV 里找回已转存文件续播。历史页显示「看到 x / y」和进度条，再次打开同一集会自动从上次位置续播；磁力记录仍是回详情页重新选源。每条历史右侧有单独的删除按钮；从播放页点「换一个片源」时会移除旧播放页的返回栈项，返回时不会重新启动旧片源并把历史改回旧源。

仍**没有**接入的部分：逐行波形级的字幕对齐；代码签名。请继续看「边界」。

## 运行

### 打包版（推荐）

从 [Windows Release](https://github.com/Samuel5945/CloudTV/releases/latest) 下载 `CloudTV-Setup-0.7.0-x64.exe` 安装；或者下载 `CloudTV-win-x64.zip` 解压后双击 `CloudTv.exe`。这是 x64、自包含的 WinUI 3 应用，不需要另装 .NET；需要 Windows 10 1809 或更高版本。本次实际验证环境是 Windows 10 22H2（19045）x64。

也可以运行 `windows/dist/CloudTV-Setup-0.7.0-x64.exe` 安装：向导里有「安装位置」页，可选任意当前用户有写权限的目录（默认 `%LOCALAPPDATA%\Programs\CloudTV`，无需管理员权限）；可勾选桌面 / 开始菜单快捷方式。安装/升级前会自动尝试关闭正在运行的 CloudTV；所选文件夹若不是空文件夹、也不是已有的 CloudTV 安装，会被拒绝，避免卸载时误删其他文件。卸载器在安装目录，也会登记到 Windows「应用和功能」；卸载会移除程序文件、快捷方式和登记。交互式卸载会询问是否同时删除 `%LOCALAPPDATA%\CloudTV` 下的登录会话、收藏、历史、设置、缓存和日志（默认保留）；静默卸载 `/S` 同样保留数据，需要清空请手动删除该目录。安装器未签名，SmartScreen 可能提示。

夸克 / 百度扫码登录窗口使用系统的 WebView2 Runtime（Windows 11 和大多数新版 Windows 10 已自带；本机为 159.0.4402.78）。

第一次播放时会把内置的 `Assets/mpv/mpv-runtime.zip`（约 49 MB）解压到本机应用数据目录，并开始 P2P 下载。

### 从源码构建

需要 .NET 10 SDK。在 `windows` 目录执行：

```powershell
pwsh .\build.ps1
# 产物：CloudTv.Desktop\bin\x64\Debug\net10.0-windows10.0.19041.0\win-x64\CloudTv.exe
```

### 构建安装包

需要 NSIS 3.x。在 `windows` 目录执行 `pwsh .\build-installer.ps1`：先发布到 `dist\CloudTv-win-x64`，再生成 `dist\CloudTV-Setup-<version>-x64.exe` 和 `.sha256`。`-SkipPublish` 可跳过发布直接复用现成目录。

`build.ps1` 会依次查找 `CLOUDTV_DOTNET` 环境变量、`%USERPROFILE%\.dotnet10\dotnet.exe` 和 PATH 上的 `dotnet`。本机 SDK 在 `%USERPROFILE%\.dotnet10`。加 `-Configuration Release` 可构建 Release，`-Run` 会在构建后启动。

### 真实端到端冒烟

先构建 Debug，再执行：

```powershell
pwsh .\tools\run-smoke.ps1
```

它会用 `--smoke` 启动应用（独立 profile，不碰正常数据），真实走一遍：在线搜索「教父」→ 打开在线详情 → 查《星际穿越》片源 → 搜索真实网盘分享（PanSou）并查看夸克分享里的实际视频文件 → 收藏 → 查剧集 S01E01 片源 → 搜索开放影片 **Sintel** 并通过 Torrentio / Knaben 的真实免费磁力源用 mpv 播放 → 加载外挂字幕并调延迟 → 关闭 Knaben 后再查《星际穿越》只剩 Torrentio，关闭夸克分享后不返回夸克链接 → 收藏 / 历史 / 设置。

- 需要网络与 P2P；会真实连接 BitTorrent 节点（测试片源是 CC-BY 的 Sintel，约 557 MB，验证只下载开头少量分片）。如不准备使用 P2P，请不要运行这一步。
- 单次约 1–4 分钟（取决于节点发现速度）。某个候选在 60 秒内没取到种子元数据时，脚本会自动换下一个候选，最多 3 个。
- 成功标准：36 项检查全部通过。产物在 `artifacts\screenshots`：23 张界面截图、`smoke-report.json`，以及 `16-player-live.png`（真实窗口抓屏，能看到 mpv 正在播放的画面与测试字幕）。
- 上一次验证结果见 [smoke-report.json](artifacts/screenshots/smoke-report.json)；截图的说明见下面「截图」。

另有独立的 torrent 流探测工具：`windows\tools\TorrentProbe`（`dotnet run --project tools\TorrentProbe -- "<magnet>" <cache> 90`），用于单独验证旧的 MonoTorrent 路径（应用已改用 libtorrent）。

### 离线架构回归

不需要网络或窗口的传输、生命周期、状态与凭证测试（15 项）：

```powershell
# windows 目录；若 dotnet 不在 PATH，用 %USERPROFILE%\.dotnet10\dotnet.exe
dotnet run --project .\tests\ArchitectureTests\ArchitectureTests.csproj -c Debug
```

覆盖：Range 206 校验 / 拒绝非 0 位置的 200 / 503 重试 / 取消 / 4 MiB 预读合并、Range 服务端请求排空与客户端断开取消、Job Object 父进程退出连坐、单实例互斥、每集历史与坏状态文件回退、DPAPI 明文迁移与存取。

### 重新抓取演示素材

`python .\tools\fetch_media.py`：从 Cinemeta / Metahub 下载 15 条本地精选片单的海报与背景，下载 Sintel 预告片，并从仓库已有的 wordmark / Android 图标生成应用图标。需要 Pillow 和网络。

## 实现结构

```text
windows/
├─ CloudTv.Desktop/
│  ├─ App.xaml(.cs)              入口、主题、数据目录、在线缓存、冒烟入口
│  ├─ MainWindow.xaml(.cs)       自绘标题栏、导航、窗口尺寸
│  ├─ Controls/MediaCard.*       海报卡片
│  ├─ Models/                    MediaItem、SourceCandidate、HistoryRecord、请求记录
│  ├─ Pages/                     Home / Search / Detail / Player / Favorites / History / Settings
│  ├─ Services/
│  │  ├─ Catalog.cs              本地精选片单 + 已缓存的在线条目
│  │  ├─ LocalStore.cs           state.json（后台单写者、备份、按集历史）
│  │  ├─ OnlineCatalog.cs        TMDB 中文 + Cinemeta：搜索、详情、在线缓存
│  │  ├─ SourceSearchService.cs  Torrentio + Knaben：过滤 / 去重 / 标签 / 排序
│  │  ├─ TorrentStreamService.cs TorrentSharp.Wrap / libtorrent：元数据、选文件、会话
│  │  ├─ TorrentReadScheduler.cs 多读者取片窗口（Playback / Probe / Background）
│  │  ├─ RangeHttpServer.cs      带随机令牌的 127.0.0.1 Range 流服务器（请求登记 / 断开取消）
│  │  ├─ HttpRangeStream.cs      网盘 Range 读取：4 MiB 预读、206 校验、同站凭证、重试
│  │  ├─ PlaybackSession.cs      一次播放独占的资源与启动/停止状态机
│  │  ├─ PlaybackManager.cs      跨页面串行化 Begin / End
│  │  ├─ MpvRuntime.cs           首次播放时解压内置 mpv 运行时
│  │  ├─ MpvPlaybackSession.cs   --wid 渲染子窗口（不接收输入）+ mpv 进程管理 + 控制
│  │  ├─ MpvIpcClient.cs         mpv JSON IPC（断连快速失败）
│  │  ├─ ChildProcessJob.cs      Job Object：父进程退出时清理 mpv / PanSou
│  │  ├─ DiagnosticsLog.cs       后台滚动日志（logs\cloudtv-*.log）
│  │  ├─ Dpapi.cs                Windows DPAPI cookie 加密
│  │  ├─ SingleInstanceGuard.cs  命名互斥量单实例
│  │  ├─ PanSouShareService.cs   PanSou Windows sidecar：夸克 / 百度公开分享搜索
│  │  ├─ CloudShareService.cs    夸克网盘匿名解析：分享 token → 目录 → 视频文件列表
│  │  ├─ CloudCredentialStore.cs 夸克 / 百度登录会话 cookie（DPAPI 加密存储）
│  │  ├─ SmokeRunner.cs          36 项真实端到端检查与截图
│  │  └─ TorrentDiagnostics.cs   --torrent-test 开发诊断
│  └─ Assets/
│     ├─ Data/catalog.json       15 条本地精选（中文标题 / 简介 / 演职员）
│     ├─ Media/                  海报、背景、Sintel 预告片
│     ├─ mpv/mpv-runtime.zip     mpv.exe + d3dcompiler_43.dll + 许可文件
│     └─ pansou/                 pansou.exe（Go 1.27.5 win-x64，MIT）+ 许可 / 来源说明
├─ tools/                        run-smoke / capture-live-window / TorrentProbe / fetch_media
├─ tests/ArchitectureTests/      15 项离线回归（无第三方包）
├─ artifacts/                    preview.jpg、screenshots/
├─ build.ps1
└─ README.md
```

### 播放链路

1. 详情页选中候选后，把 `MediaItem + SourceCandidate + 季/集` 交给 `PlayerPage`。
2. `TorrentStreamService` 用 TorrentSharp.Wrap / libtorrent `AttachMagnet` 添加磁力并 `Start`，`WaitForMetadata` 最长 60 秒；进度阶段实时上报到播放页加载层。
3. 从 `TorrentManager.Files` 选文件：优先 Torrentio 的 `fileIdx`，其次对剧集按 `SxxExx` 匹配文件名，最后才取最大视频文件；仅该文件设为 `High`，其余 `DoNotDownload`。
4. 每个 HTTP Range 请求用 `TorrentManager.OpenFileStream`（libtorrent 按 piece deadline 流式返回）打开独立读取流；`RangeHttpServer` 用本机 TcpListener 提供带 token 的 Range HTTP（不会依赖 HttpListener 的 URL ACL），并并发处理首尾读。`TorrentReadScheduler` 把请求分成 Playback / Probe / Background，只有主播放读者推进 12 MiB 取片窗口；字幕对齐走单独的 Background URL。
5. `PlaybackSession` / `PlaybackManager` 独占 mpv、torrent 和 Range 服务：`MpvPlaybackSession` 创建 Render-only Win32 子窗口放在 `VideoHost` 的位置，以 `--wid=<hwnd>` 启动内置 mpv 并通过 `--input-ipc-server` 通信；mpv 的 OSC 和输入绑定关闭，键盘快捷键由 XAML 页面处理。界面每 500ms 通过 IPC 读 `time-pos / duration / pause / eof-reached`，并显示 torrent 的连接数 / 下载速率 / 缓存进度。
6. 离开播放页、切源、重试或关闭窗口会走同一个可等待清理链：取消初始化、等活跃 Range 请求结束、关闭 mpv、关闭 Range 服务、停止 torrent 并 `DetachTorrent`；mpv / PanSou 还在带 `KILL_ON_JOB_CLOSE` 的 Job Object 里，主进程异常退出也不会留下子进程。

### 本机数据

正常运行时所有状态在 `%LOCALAPPDATA%\CloudTV\`：

| 路径 | 内容 |
| --- | --- |
| `state.json` | 收藏、历史（按集）、设置；`state.json.bak` 是上一份有效副本，坏文件保存为 `state.json.corrupt-*` |
| `online-cache.json` | 打开过的在线条目元数据（最多约 120 条） |
| `cloud-session.json` | 夸克 / 百度会话，cookie 已 DPAPI 加密（旧明文文件首次读取时自动迁移） |
| `mpv\` | 首次播放解压出的 mpv.exe 等 |
| `torrents\<infohash>\` | 已下载 / 缓存的种子文件（**不会自动清理**，可手动删除） |
| `.engine\`、`logs\` | libtorrent DHT state（退出时写回）、`cloudtv-*.log` 滚动应用日志、mpv 日志（14 天后清理） |

如果 `%LOCALAPPDATA%\CloudTV` 不可写，会回退到 exe 旁的 `profile\`。冒烟使用同目录的 `smoke-profile\`。

## 验证结果

最近一次 `run-smoke.ps1`（2026-12-26，Windows 10 22H2 x64 / 19045 / 200% DPI）**36/36 项通过**（libtorrent 引擎），23 张截图；另用合成的 180 秒语音节拍 + 偏移 4.7 秒的 SRT 经 --subtitle-align-verify 验证，得到 shift=-4.70、置信度 0.997：

- 发现页加载 TMDB 实时热门片单（电影 20、剧集 20）；搜索页空查询加载 40 条实时片库；TMDB 在线搜索「沙丘」20 条、「教父」找到 `tt0068646`；电影 + 科幻题材筛选 20 条；空结果状态。
- 在线「教父」详情（中文标题、简介、海报）；真实磁力搜索 24 条候选；《星际穿越》真实磁力 24 条候选；默认按做种数排序；切到画质优先后 `topScore=84`；收藏持久化。
- 剧集 S01E01 真实片源 24 条候选。
- 在线搜索到开放影片 Sintel（`tt1727587`）；真实免费磁力搜索 24 条；通过 **mpv 显示首帧**（本轮自动换到第 2 个候选后成功；以前曾在第 1 或第 3 个候选成功，换源路径可用）；mpv 报告有效时长约 888–889 秒；播放位置前进到约 8 秒；历史写入 1 条（本轮示例 `720P H.264 · 137 MB`，来源 Torrentio；也成功播放过 1080P / 557 MB 的 Knaben 源）；设置开关写入偏好。
- 字幕测试：本轮选中的 Sintel 片源加载了外挂字幕并成功选中，可读取 1 条音轨；`+0.3 秒` 的 `sub-delay` 写入并回读成功（之前 1080P 片源还列出过 12 条字幕轨道）。真实播放窗口截屏里能看到雪地画面底部显示测试字幕「CloudTV · 外挂字幕已加载」。
- 来源管理：通过设置开关关闭 Knaben 后重新查《星际穿越》，24 条候选全部来自 Torrentio（`origins=[Torrentio]`），没有 Knaben 请求结果。
- 网盘分享：PanSou 搜索《星际穿越》返回 5 条（夸克），聚合调用正常；关闭「夸克网盘分享」后搜索《奥本海默》返回 0 条（providers=[]），没有夸克链接。
- 分享文件解析：点开《星际穿越》第一条夸克网盘分享，匿名解析出 1 个大于 5MB 的视频（`Interstellar (2014) - 2160p UHD BluRay HDR HEVC DTS 1.mkv`，70.2 GB）。两条都没有使用账号 cookie。
- 百度分享解析：`BaiduShareService` 现在会递归展开目录（`root=0&dir=...`，最多 24 个目录 / 100 个视频）。用 PanSou 测试里的真实分享（`18T1CvYMISp2VVpeVnIArow`，提取码 623f）验证，解析出 30 个视频，首个是「甄嬛传 - S01E02 - 受青睐甄嬛获封莞常在.mkv」（1.87 GB）。
- 百度转存：用同一个真实分享测试，`share/transfer` 成功把 S01E02 转存到账号的 `/CloudTV/`（to_fs_id 647017157949084）。
- 百度视频播放已通：普通的 `/api/filemetas` dlink 对转存后的视频返回 403（hitcode 119），改用 `api/mediainfo?type=VideoURL&...&dlink=1&media=1&origin=dlna`（UA 用 `netdisk`）拿到 dlink，302 → 签名地址 → HttpRangeStream Range 读取。mpv 实测该集时长 2708 秒、位置 0.1s → 3.6s；截图 `artifacts/baidu-play-verify.png`（测试标题用的是「星际穿越」，文件信息显示 S01E02 / 1.7 GB）。
- 另外把 PanSou 里 5 个能产出 Baidu 链接的插件（aikanzy、hdmoli、nsgame、pan666、rrbt）编进测试 binary，试了「流浪地球2」「庆余年」两个关键词；这些插件返回 0 或 -1，没有产出 Baidu 分享。该实验 binary 没保留，当前仍是原来的 PanSou。百度搜索索引本身偏少。
- 百度分享搜索补齐：`SearchBaiduShares` 开启时，除了本地 PanSou sidecar，还会调用 PanSou 官网公共 API `https://so.252035.xyz/api/search?kw=<关键词>&cloud_types=baidu`（返回 `merged_by_type.baidu`），与本地结果按 URL 去重合并。`--pansou-web-verify 甄嬛传` 实测拿到 `baidu=1` 条（`pan.baidu.com`、带密码、备注「后宫·甄嬛传」）。关闭百度来源开关时不会调用该 API。来源是公开第三方服务，可能限流或变化。
- 完整数据（包括实际哈希、文件、检查明细）以 [smoke-report.json](artifacts/screenshots/smoke-report.json) 为准。

在线字幕检查：OpenSubtitles 返回 40 条字幕（其中 2 条中文）；自动选择并下载第一条中文字幕，加载到 mpv 后检查到外挂字幕已选中。

登录窗口修复：受限进程读不到 `%LOCALAPPDATA%\CloudTV` 时，会用 exe 旁的 `profile` 目录（对 profile 做真实写入探测），WebView2 数据目录也有独立的可写回退。

夸克转存播放实机验证（使用真实扫码保存的账号会话，`--quark-play-verify`）：
- 解析 `https://pan.quark.cn/s/23a0174e7eb9` 的视频：`Interstellar (2014) - 2160p UHD BluRay HDR HEVC DTS 1.mkv`，70.2 GB。
- 账号已有转存时复用；成功取得下载地址，并确认 CDN Range 返回 HTTP 206（文件头 `1A45DFA3`，MKV）。
- 经本机 `RangeHttpServer` 启动 mpv 后，`IsPlayingForSmoke=true`，mpv 报告时长 10144.2 秒；3.5 秒后位置从 0.0 前进到 1.1 秒。截图：`artifacts/quark-play-verify.png`。转存测试文件在账号的 `TVCloud/23a0174e7eb9/` 里（可手动删除）。

登录窗口实测：`CloudTv.exe --cloud-login quark` 和 `--cloud-login baidu` 都能打开真实的 WebView2 窗口并加载对应网页——夸克页面直接显示二维码，百度页面打开 `pan.baidu.com/disk/main` 并在登录后进入网盘页；窗口截图在 `artifacts/login-quark.png` 与 `artifacts/login-baidu.png`。受限进程读不到 `%LOCALAPPDATA%\CloudTV` 时，会先做真实写入探测，退回 exe 旁的 `profile`，WebView2 数据目录也单独回退；这修复了「登录窗白屏、WebView2 目录 Access denied」的问题。**已用真实夸克账号和百度账号扫码**。夸克会话已接到界面并完成转存播放（见上）。百度第一次保存过早（BDUSS 出现在 passport 登录页时还没完成登录），改为等 `pan.baidu.com/disk/main` 页面出现后再保存；重新打开后进入网盘页并自动保存了带 `STOKEN` 的完整会话。保存的百度 cookie 已验证：`gettemplatevariable` 返回 `errno=0` 和 bdstoken，`xpan/file?method=list` 返回 `errno=0`（根目录 10 项）。

### 截图

- 除播放页外，截图由应用内 `RenderTargetBitmap` 生成（2070×1362）。
- `RenderTargetBitmap` 不含 `--wid` 的 mpv 视频表面，因此 `16-player.png` 是 `tools/capture-live-window.ps1` 抓到的真实窗口像素（DWM 可见边界，2074×1365），`16-player-live.png` 是同一张原始抓屏。截图里同时可见 Sintel 的雪山画面、播放时间、暂停按钮与 P2P 连接 / 速度 / 缓存状态。
- 冒烟在 UI 线程调用真实的页面逻辑与导航入口，没有外部鼠标 / 键盘自动化。实际鼠标操作未单独回归。

## 边界与注意事项

| 模块 | 0.7.0 状态 |
| --- | --- |
| 发现 / 搜索 / 详情 / 选源 / 播放 / 收藏 / 历史 / 设置 | 已实现（真实链路） |
| TMDB 中文搜索、在线详情 | 已接（第三方公开 addon） |
| 免费磁力搜索 | 已接：Torrentio + Knaben 公开索引 |
| 播放 | 已接：libtorrent（TorrentSharp.Wrap 4.1.1）+ mpv（嵌入式，`--wid`） |
| 搜索来源管理 | Torrentio / Knaben 可独立开关；关闭即停止查询 |
| 网盘公开分享搜索（夸克 / 百度） | PanSou + 公共 Baidu API；标题、提取码、来源、「打开分享页」；夸克 / 百度可独立开关 |
| 网盘分享文件解析 | 夸克：匿名递归解析视频；百度：登录会话下验证提取码、递归解析目录（已实测 30 个视频） |
| 夸克 / 百度网盘登录会话 | WebView2 扫码登录窗口已接；自动检测登录、保存 cookie、可重新登录 / 断开；真实夸克与百度账号均已扫码验证（百度已能读取账号根目录） |
| 夸克登录后的转存、内置播放与本机中转 | 已接：TVCloud/&lt;shareId&gt; 转存 → 账号下载地址 → HttpRangeStream → RangeHttpServer → mpv；真实账号已验证 |
| 百度登录后的转存 | 已接：真实分享转存到 `/CloudTV` 成功 |
| 百度登录后的内置播放与本机中转 | 已接：mediainfo 视频 dlink → 302 签名地址 → HttpRangeStream → RangeHttpServer → mpv；实测 2708 秒并推进到 3.6 秒 |
| 字幕 / 音轨选择、外挂字幕、字幕延迟 | 已接（mpv track-list / sid / aid / sub-add / sub-delay） |
| 在线字幕搜索（OpenSubtitles v3） | 已接：中文优先、下载并加载为外挂字幕 |
| 自动字幕对齐 | 已接：OpenSubtitles 自动匹配、按发行名词元排序、FPS 失配用 sub-speed 缩放；对外挂/在线字幕可做音频全局平移对齐（±300s，匹配度<2%不应用）；逐行波形对齐尚未实现 |
| 云同步、多用户、远程控制 | 未做 |
| 安装包 | NSIS 安装器已做（`.exe`，可选安装位置、快捷方式、卸载）；卸载会关闭运行中实例、保护非空目录、清理自身文件/快捷方式/登记，交互式询问是否删除用户数据；未签名，自动更新未做 |

几点真实世界的提醒：

- 公开磁力索引的可用性、做种数量和下载速度不由本应用控制；有些候选会取不到 metadata 或很慢。失败时点「重试」或「换一个片源」，`run-smoke.ps1` 会自动最多尝试 3 个候选。首次 metadata 等待上限是 60 秒。
- 你通过 BitTorrent 直接与其它节点交换数据，会暴露你的 IP；请只访问你有权访问的内容。
- Torrentio、Knaben、TMDB addon 都是第三方服务，可能限流、变更或不可用。在线搜索的结果随第三方的索引变化。
- 下载缓存不会自动清理；在 `%LOCALAPPDATA%\CloudTV\torrents`（或回退的 `profile\torrents`）下，自己删掉对应目录即可；`online-cache.json` / `state.json` 也可以直接删掉重置。
- 目前只验证 x64 Windows 10 22H2。没有在 Windows 11、ARM64、HDR 显示链路上验证。

下一步优先级：逐行/波形级字幕对齐 → 磁力播放启动速度优化 → 代码签名与自动更新。

## 开发小工具

- `CloudTv.exe --torrent-test "<magnet>" "<log-file>"`：在应用进程内跑一次真实的 TorrentStreamService 会话并写日志，用于隔离是否引擎 / 网络问题；不会打开播放器窗口（会创建主窗口）。
- `CloudTv.exe --cloud-login quark|baidu`：直接打开对应的 WebView2 登录窗口（不走主窗口），用于测试登录页加载；正常使用请走「设置 → 网盘连接 → 扫码登录」。
- `tools\TorrentProbe`：独立控制台 probe，验证 MonoTorrent 元数据 + HTTP Range 读取；与应用的引擎设置保持一致。
- `tools\capture-live-window.ps1`：抓一个窗口的可见像素；`run-smoke.ps1` 用它生成播放页实景截图。
- `--smoke <dir>`：冒烟的入口；不要手动并发运行两个 smoke（会共用固定的 `smoke-profile`）。

## 素材与许可

- 本地 15 条精选的元数据与图片来自 Cinemeta / Metahub；图片版权归原权利人，仅用于演示，不在代码许可范围内。在线条目的标题、简介、海报来自 TMDB 中文 addon。
- 本地预览用 Sintel 预告片与端到端验证用的 Sintel 正片 torrent 均为 Blender Foundation 的 *Sintel*，**CC BY 3.0**（<https://durian.blender.org/> · <https://creativecommons.org/licenses/by/3.0/>）。
- **libtorrent 2.x**（BSD-3-Clause）经 **TorrentSharp.Wrap 4.1.1**（NuGet）接入 —— Windows 磁力引擎；`tsw.dll` 随包发布。**MonoTorrent 3.0.2**（MIT）仍被开发用 `tools\TorrentProbe` 引用，不再是应用播放路径。
- **PanSou**（MIT，`fish2018/pansou` @ `221665f`）—— 网盘公开分享索引；`Assets/pansou/` 内含项目补丁后的 Windows CLI 与许可证。它只返回公开分享链接；实际的网盘下载 / 转存仍需你自己在对应网盘完成。
- **mpv** Windows x86_64 build `20261210-git-afd386480c`（<https://github.com/shinchiro/mpv-winbuild-cmake>），GPLv2+；`mpv-runtime.zip` 内含 `LICENSE-mpv.txt` / `LICENSE-mpv-GPL.txt`，其中 `d3dcompiler_43.dll` 来自同一 mpv 归档。
- 应用图标来自仓库现有的 Android 启动图标；wordmark 来自仓库的 `web/wordmark.png`；代码沿用仓库的 GPL-3.0 许可。
