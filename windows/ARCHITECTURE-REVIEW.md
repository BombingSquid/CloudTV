# CloudTV for Windows 架构评审

评审对象：`windows/CloudTv.Desktop`（0.7.0，HEAD `f00d921`）。  
方式：阅读播放、流媒体、持久化与进程生命周期代码；对照 2026-12-26 的 `run-smoke.ps1` 结果和本机进程状态。本轮只做评审，没有改产品代码。

## 一、结论

现在的 Windows 版不是一堆互不相关的 bug，而是三个结构性假设已经不成立：

1. **页面是资源的所有者。** `PlayerPage` 同时创建 mpv 进程、Win32 子窗口、libtorrent 会话、本机 Range 服务和全部定时器，页面导航/关闭时靠 `async void`、丢弃 Task 和 generation 计数来清理。资源生命周期没有唯一主人。
2. **流媒体层假设只有一个顺序读者。** libtorrent 的取片窗口是全局单例状态，但 mpv 会长连接读头、读尾、拖动后留下旧连接，字幕对齐还会再开一个从 0 开始的 mpv。多读者之间没有仲裁。
3. **XAML 和 mpv 是两个互不知情的窗口世界。** `--wid` 子窗口盖在 XAML 视频区域上，形成 airspace：加载层、浮层、控件都没有办法真正叠在视频上。最近的全屏改动是在这个约束下保留控制行，不是解决约束。
4. 在这三条之上还有一层组织问题：`App.Shell / App.Store / App.Online / TorrentStreamService.Shared` 是全局静态服务，页面 code-behind 直接编排所有依赖，播放状态没有显式状态机。于是并发、失败和退出路径只能靠补丁维持。

**冒烟 36/36 通过和上述问题同时存在。** 本次 smoke 是 18:32–18:35 跑完的 36/36，但它直接调用页面内部方法（例如 `ToggleFullScreenForSmoke`），不经过真实鼠标/键盘，也不验证「加载中关闭窗口」「mpv 崩溃」「第二个实例」等生命周期路径。评审时本机还有 3 个没有 CloudTv 父进程的 mpv，路径都是本项目的 Debug `profile\mpv\mpv.exe`，启动时间 16:04、16:15、16:21。这是生命周期问题不是理论风险。

```
PlayerPage (1492 行；UI + 生命周期 + 控制)
  ├─ MpvPlaybackSession ── mpv.exe --wid=<Win32 child HWND>
  ├─ TorrentSession ───── libtorrent / TorrentSharp.Wrap
  │     └─ RangeHttpServer ── PositionTrackingStream ── PieceWindowPriority
  └─ RangeHttpServer ── HttpRangeStream ── 网盘 CDN
App 静态全局：Shell / Store / Online / TorrentStreamService.Shared
```

## 二、P0：会造成资源泄漏、卡死或播错的问题

### 1. 播放资源没有单一所有者，退出路径不可靠

- `PlayerPage.OnNavigatedFrom` 只做 `_ = StopCurrentAsync()`，清理不等待也不受控；`OnNavigatedTo` 是 `async void`。`StartPlaybackAsync` 用 `generation` 检查时代替所有权的线性化，检查通过后到真正给 `_mpv` 赋值之间还有 await（如 `SetPausedAsync`），导航恰好发生在窗口期时，清理方看到的 `_mpv` 还是 null，随后旧任务重新挂上播放器。这是竞态，不是内存泄漏级别的小问题。
- 窗口关闭时 `App` 只同步等了一下 `TorrentStreamService.Shared`：

  ```csharp
  Shell.Closed += (_, _) =>
      TorrentStreamService.Shared.DisposeAsync().AsTask().Wait(1500);
  ```

  `PlayerPage` 的 mpv 和本机 Range 服务不在这个清理范围内；`Environment.Exit`（冒烟收尾和多个诊断命令）更是直接绕过所有 `await`。`Shell.Closed` 里在 UI 线程 `.Wait()` 一个会捕获 UI 同步上下文的异步清理，还有 1.5 秒死锁窗口，超时后清理未完成进程就退出。
- 子进程没有放进 Windows Job Object，也没有父进程死亡监视。CloudTv 一旦退出、被结束或崩溃，mpv（以及 PanSou 在调用方取消时）可以继续活着。本机那 3 个孤立 mpv 就是此路径的直接证据。
- `TorrentSession.DisposeAsync` 只等了 Range 服务的 accept loop，**不等正在 HandleClientAsync 的请求**；随后就 `manager.Stop()` / `DetachTorrent`。那些请求还在用 `TorrentManager.OpenFileStream` 返回的原生流，存在与 detach 竞争、抛异常甚至原生层访问已释放对象的窗口。`RangeHttpServer` 的连接任务也是 `_ = Task.Run(...)`，没有登记。
- 没有单实例保护。两个 CloudTv 会同时写同一份 `state.json` / `online-cache.json`，并同时尝试监听固定的 6881 端口。

**应建立的规则：** 一次播放由一个 `PlaybackSession` 独占资源，明确状态 `Preparing → Buffering → Playing → Ended / Failed → Disposed`；所有资源由它创建、由它释放；`DisposeAsync` 幂等、可等待、有顺序（取消所有工作 → 停止接收新请求 → 等活跃请求结束 → 停 mpv → 停 libtorrent → 释放本机端口）；应用退出只调用「停止当前会话 → 等待完成」，不在 UI 线程 `.Wait()`。子进程统一放进带 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的 Job Object 作为兜底。

### 2. 网盘 Range 链路：协议不完整，而且以 64 KB 为粒度重发 HTTP

- `RangeHttpServer` 的发送缓冲是 64 KB，每读一次就调用一次源的 `ReadAsync`；`HttpRangeStream.ReadAsync` 每次都新建一个 `HttpRequestMessage`/`GetAsync`。结果是 mpv 的一个大 Range 响应会在上游拆成大量独立 HTTP 请求（100 MB 约 1600 次），没有块缓存、预读和合并，CDN 延迟和连接建立成本直接乘上去。这解释了为什么「网盘实测能播」但体验不可靠/偏慢。
- **Range 语义有实质错误**：上游对 Range 请求返回 `200 OK` 时也被当成成功；代码读取响应体开头的 `want` 字节并让本地 `_position` 增加。只要当前位置不是 0，这会把文件开头的数据接到中间，造成静默损坏。正确做法是只接受与请求范围一致的 `206`（含 `Content-Range` 校验），在非 0 位置拒绝 200。
- **凭证跨域泄漏**：重定向循环中每次都会把原 provider 的 `Cookie`、`Referer` 附到新 URL 上，不检查主机。签名 URL 302 到别的域时会把账号 cookie 一起发过去。
- 静态 `HttpClient` 是无限超时；没有重试、退避、块级缓存和失效签名 URL 的刷新策略。CDN 挂起时只能等取消，mpv 会表现为永远缓冲。
- `RangeHttpServer` 没有连接/请求超时，接受连接后不限并发，读头可能永久占着一个 Task；也没有在客户端断开时立刻取消当前上游读。并发模式下每个请求的 CTS 只链到 `_stop`，旧的 seek / 尾部探测请求会继续跑。

**应建立的规则：** 定义 `SeekableMediaSource`（长度、`OpenRange(start,end)`、可取消），在其上做有界的块预读/合并缓存；Range 解析严格化；重定向只在同源 provider 内携带 Cookie（认证头按主机白名单），跨域就剥掉；所有请求有超时和错误分类（可重试 / 认证失效 / 内容不存在）；服务端跟踪并排空每个请求，连接有上限。

### 3. libtorrent 优先级策略假设只有一个读者，实际有多个

- `PieceWindowPriority` 只有一份「当前窗口」，由所有 `PositionTrackingStream` 的每次读调用 `Report(position)` 驱动。mpv 同时读头、读尾、seek 后旧连接还在读；「自动对齐字幕」会再起一个 mpv，从位置 0 顺序读前 10 分钟（`SubtitleAlignmentService`）。这些读者会互相把窗口拖走，出现取片抖动、旧位置下载、当前播放位置饿死。日志里出现 92 秒的 first byte 并不奇怪。
- 窗口策略本身是全局改 piece 优先级（窗口内 High，窗口外 DoNotDownload）。libtorrent 的 picker 还有自己的队列和异步应用时机，靠 `Task.Delay` 轮询等待优先级落地、再扫全量 piece 数组，既脆弱又会产生大量原生调用。一个「读取位置」在文件内有多个并发的映射（尤其 mpv 的 open-ended range 和容器索引探测）并不等于播放位置。
- 引擎是 `static Shared`，缓存按 `torrents/<hash>` 永久留着，手动清理；DHT 状态在创建 client 后立即 `GetState()`（此时通常没有多少状态），退出时不落盘；`ListenOn(IPAddress.Any, 6881)` 硬编码端口，没有设置入口；销毁与 500 ms 状态 Timer 回调之间只有 `_disposed` 检查和 try/catch 包着原生调用，不是可靠的生命周期。
- 字幕对齐把「分析音频」变成「再下载前 10 分钟的原始视频比特流」，和播放抢同一份带宽/取片窗口；它不应该能改变正在播放会话的调度。

**应建立的规则：** libtorrent 放进一个串行化的 engine actor（所有原生调用都在同一队列，销毁也要排队）；调度器接收「读者意图」而不是原始 position：播放游标有最高权重和固定预读长度，文件尾部索引探测是一个有截止时间的小需求，字幕对齐是明确的最低优先级后台任务（或者直接不占用播放会话，独立限速）；seek 时取消/作废旧读者，旧请求不能继续驱动窗口。不要靠逐 piece 全局覆盖和轮询来模拟流式调度。

## 三、P1：架构层面的体验与可维护性问题

### 4. XAML + mpv 子窗口（airspace）决定了 UI 的上限

- `MpvPlaybackSession.CreateChildWindow` 用 `CreateWindowExW("STATIC", ...)` 创建 `WS_CHILD | WS_VISIBLE` 窗口盖在 `VideoHost` 上，mpv `--wid` 画进去；WinUI 3 的 XAML 内容无法画在这个原生子窗口之上。`LoadingLayer` 也在 `VideoHost` 里面，所以 mpv 一启动就会盖住「正在缓冲画面」等文本；如果要加自定义的暂停/进度浮层，同样做不到。
- 当前全屏为了有控件保留了 PlayerHeader / SeekRow / BottomInfoRow，这不是真正的沉浸全屏（视频只占剩余区域）。而 `--osc=yes` + `--input-default-bindings=yes` 又让 mpv 自己画一套控件，窗口模式下与 XAML 的进度条重复；`--input-conf` 忽略 Esc/F11/q/f 是为了防止 mpv 退掉自己。问题是 mpv 子窗口拿到键盘焦点后，Page 上的 `KeyboardAccelerator` 不一定还能收到 F11/Esc；冒烟只直接调用 `SetFullScreen`，没有验证真实按键。这个要实测，但结构上就是两套输入/焦点系统。
- 视频位置只在 XAML `SizeChanged` 时重新算，并换算 `RasterizationScale`。跨显示器 DPI 变化、窗口层级/布局变化不一定触发；全屏状态也是本地 `_isFullScreen`，系统/用户改变 presenter 后没有同步。`SetPresenter` 失败时 chrome 和 presenter 可能处在不同状态。
- 页面导航离开后 mpv 子窗口仍在屏幕上，靠异步 Dispose 收尾，进一步放大了上面第 1 条的竞态。

**决策建议：** 二选一，不要再在 `--wid` 上贴 UI 补丁。

- **短期（推荐）**：窗口模式保留「XAML 外围 + mpv 原生视频区域」，视频区域内不使用 XAML 浮层；全屏时让 mpv 成为独立无边框顶层窗口（或至少由 mpv 自己占满屏幕），控制只用 mpv OSC，退出全屏通过 mpv 的按键绑定 → IPC 脚本或全局热键回到应用。焦点、键盘、DPI 都归一个窗口系统。
- **长期（要真正的内嵌 UI 时）**：走 libmpv render API + WinUI `SwapChainPanel`/Windows.Graphics 合成，把视频帧当纹理合成进 XAML，才能自由叠加浮层。这是一项独立的播放器内核工程，不是页面层改动。

### 5. 页面控制器 + 轮询 IPC + 同步整文件写：状态与线程模型太粗

- `PlayerPage` 1492 行里同时是 View、控制器、状态机、资源清理和冒烟测试挂钩；`DetailPage` 1000+ 行；`App.xaml.cs` 666 行把启动、诊断命令、15 种验证流程塞在入口里。`App.*` 是 service locator，难以替换/单测。
- 每 500 ms 的 `PollPlaybackAsync` 顺序发 4 个 IPC get_property，每个 5 秒超时；`DispatcherQueueTimer.Tick` 是 `async void` 且没有重入保护，IPC 一慢就会叠加多个 poll，乱序的旧结果可以回写 UI。mpv 退出后 `MpvIpcClient` 的读循环结束，但之后新加的请求仍放进 `_pending` 等到 5 秒超时；没有连接关闭后的快速失败。应该改成：单一命令/状态流（mpv observe_property 事件 + 一个顺序消费队列），不把网络/进程 I/O 当 UI 定时器。
- `LocalStore.Save()` 在 UI 线程同步 `File.WriteAllText + File.Move`。音量滑块每次 ValueChanged 都写整份 `state.json`；播放每 4 秒、每次收藏、每个设置开关都写。文件小但这是 UI 磁盘 I/O，网络恢复/机械盘/杀软扫描时就是卡顿。`Load` 遇到损坏 JSON 直接回退为 `new AppState()`，下一次保存会覆盖原文件，收藏/历史静默丢失；没有版本号/迁移/备份。
- `RecordPlayback` 按 `MediaId` 删除所有旧记录（不分季集）。看第二集会把第一集的进度删掉，和「按集续播」的产品语义不一致。
- `CloudCredentialStore` 把完整网盘 Cookie 明文写 `cloud-session.json`，没有 DPAPI/凭据管理器保护，也没有把凭证和播放 URL 的生命周期隔离；`CloudLoginWindow` 用 URL 文本/「cookie 签名变了」推断登录成功，登录页改版就失效。`CloudCredentialStore.Save` 在 UI 线程同步写。

**应改成的形态：** `LocalStore` 做单向写队列 + 防抖 + 版本化 schema + 旧文件备份（损坏时保留再重建）；播放进度单独落盘/批量 checkpoint；凭证用 `ProtectedData`（或 Windows Credential Locker）封装，只在 provider 的 HTTP 客户端里使用；页面订阅 ViewModel/状态事件，不在 code-behind 直接拿 `_mpv`、`_torrentSession`。

### 6. 服务边界和观测性缺失

- 每个 provider/service 各自 `new HttpClient`、各自超时、各自错误文案和 JSON 解析；失败的来源在 `SourceSearchService.RunSafeAsync` 中被吞掉，只在全部失败时才显示，用户不知道结果是残缺的。这些应该是带类型化客户端的 provider 层，统一重试/限流/取消/错误分类（认证失效要能提示重新登录）。
- `App.Log` 是每个调用点同步 `File.AppendAllText` 到 exe 目录，没有锁、没有级别、没有轮转、没有大小上限；每个 Range 请求都写日志；安装目录不可写时所有日志静默消失。没有崩溃记录/结构化诊断，问题只能靠扫日志和读代码。应改为 LocalAppData 下的异步滚动日志，并对 URL、Cookie、token 做脱敏。
- `App` 里塞了 `--quark-verify`、`--baidu-play-verify`、`--torrent-play-verify`、`--subtitle-align-verify` 等产品入口不用的诊断流程并直接 `Environment.Exit`；`*ForSmoke` 成员散落在生产 Page 中。测试面比产品面还侵入。

## 四、P2：验证与发布架构

- 现有 36 项 smoke 证明「网络正常时主流程能走通」，证明了真实链路有价值；但它不经过真实鼠标/键盘，不覆盖失败、取消、竞态、真实退出；通过 `ToggleFullScreenForSmoke` 直接改变量拿结果。没有针对 Range 解析/HTTP 语义、块缓存、状态存储迁移、IPC 断连、会话状态机的离线可重复测试。
- 发布只有未签名 NSIS 安装包、无自动更新、无崩溃上报；只验证过 x64 Windows 10 22H2。README 的「已实现」清单增长得比架构抽象快：每次新功能都往 `PlayerPage` / `App` / 静态服务里加分支（如字幕对齐、云盘 WebView、字幕 FPS 缩放），这不是可持续的扩展点。

## 五、建议的目标结构和落地顺序

目标结构（不用一次做完）：

```
CloudTv.App            组合根、单实例、退出协调
  PlaybackManager      一次只允许一个 PlaybackSession；状态机 + 事件
    IPlaybackEngine    TorrentEngine（独立 actor） | HttpMediaEngine
    MediaSource        Range 协议/块缓存/预读/认证/重试（唯一处理 URL 和 Cookie 的地方）
    PlayerHost         mpv 进程 + Job Object + IPC 事件；窗口模型只在这里
  StateStore           单写队列、版本迁移、备份、拆分 checkpoint
  CredentialVault      DPAPI/系统凭据
  Providers            类型化 HTTP 客户端、错误分类、取消/重试/缓存
  Diagnostics          滚动日志、脱敏、崩溃记录
Pages                 只做展示和调用 PlaybackManager 的命令
```

分四步，每步都能单独验收：

1. **止血（最先做，改动小、收益大）**：给 mpv/PanSou 加 Job Object；窗口关闭走可等待的停止流程，去掉 UI 线程 `.Wait()`；`RangeHttpServer` 登记并等待活跃请求；单实例互斥；修 `HttpRangeStream` 的 200 判定和跨域 Cookie；调用方取消时杀掉 PanSou。验收：加载中关窗口、切源、杀父进程各 20 次，没有残留 mpv/PanSou，无卡死，无状态文件损坏。
2. **播放核心抽取**：`PlaybackSession` 状态机 + `SeekableMediaSource` + 块缓存/预读 + 请求取消；把 `PlayerPage` 的两个启动路径合并成一条；先为 Range/缓存/状态机写离线单测（用本地假 HTTP 服务模拟 206、200、302、挂起、取消），再接 UI。这一步会直接消灭「播起来慢」和字幕对齐劣化播放的大部分原因。
3. **libtorrent 调度 actor 和 mpv 窗口模型**：读者意图调度、seek 失效旧请求、独立低优先级后台任务；再按上面的推荐做全屏/焦点方案并用真实键鼠验证（F11/Esc、拖动视频后按键、跨 DPI 显示器、双实例）。
4. **状态/凭证/日志/发布**：异步防抖持久化和迁移、DPAPI、结构化日志；把 smoke 和 `*ForSmoke` 从产品 App 里搬到独立测试宿主；签名/更新/崩溃上报放到最后。

不要做的两件事：不要继续在 `PlayerPage` 上叠「全屏/字幕/源」补丁来掩盖所有权和 airspace；也不要在没有离线可重复测试之前一次性大重构 UI 框架。mpv 本身不是必须换掉的，先把它当成由 `PlayerHost` 独占的外部进程来管。

## 六、最少需要补的回归场景

- 加载种子元数据中 / 解析网盘中 / mpv 启动中 / 播放中，分别关闭窗口或切源 → 没有残留进程、端口、Task；再次进入可播放。
- mpv 被外部杀掉、libtorrent 抛错、CDN 返回 200/416/302/挂起、登录过期 → 显示可恢复错误，不出现 5–20 秒卡 UI。
- 播放中拖动到文件中部 + 尾部索引读 + 后台字幕对齐同时发生 → 播放位置持续前进，不出现取片来回。
- 暂停/继续、音量连续拖动、每 4 秒进度写入、状态文件损坏/旧版本/被其他实例写 → 不卡顿、不丢上一份有效状态、按集历史正确。
- 真实输入（Windows 自动化键鼠）：全屏进入/退出、Esc/F11、需要 mpv 有焦点时仍有效；100%/125%/150%/200% DPI 和跨显示器；同一用户开第二个实例。

## 七、执行记录（2026-12-26）

以下改动按上面的顺序落地，Debug 构建 0 警告 0 错误，离线回归 15/15，端到端冒烟 36/36（详见本节末尾）。

### 已完成

- **生命周期止血**：`ChildProcessJob` 把 mpv / 字幕对齐 mpv / PanSou 统一放进 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` 的 Job Object；主窗口 `AppWindow.Closing` 改为可等待的关闭流程（`App.ShutdownAsync`），去掉了 UI 线程的 `.Wait(1500)`；`RangeHttpServer.DisposeAsync` 会等待已登记的请求处理任务结束；PanSou 在调用方取消时也会被杀掉；`SingleInstanceGuard` 用命名互斥量保证同配置只开一个实例。
- **传输层**：`HttpRangeStream` 现在严格校验 206/`Content-Range`，非 0 位置拒绝 200，带 30 秒请求超时和瞬时错误重试；Cookie/Referer 只发给原 provider 的 HTTPS 站点，跨站重定向剥掉。它保持一个上游响应并一次预读 4 MiB（`ReadAheadBytes`），RangeHttpServer 的 64 KiB 拷贝循环不再变成每个 64 KiB 一次 CDN 请求；5 MiB 文件实测只发 2 次上游 Range 请求。
- **播放所有权**：新增 `PlaybackSession`（一次播放独占 torrent/本机 Range 服务/mpv，`StartAsync`/`StopAsync` 幂等且可等待）和 `PlaybackManager`（用 `SemaphoreSlim` 串行化跨页面的开始/停止）。`PlayerPage` 不再直接持有 `_mpv`、`_torrentSession`、`_directRangeServer`、`_playCts`；直连网盘和磁力两条启动路径都交给同一个会话，失败/取消/重试都走同一条清理链。
- **libtorrent 调度**：`TorrentReadScheduler` 替代单游标 `PieceWindowPriority`，按 HTTP Range 请求区分 Playback / Probe（≤2 MiB 的尾部索引探测）/ Background；只有 Playback 读者按最近活动驱动窗口，所有状态和 SetPiecePriority 在同一把锁内。Background 用独立的第二个 `RangeHttpServer` URL（`TorrentSession.BackgroundUrl`），字幕对齐不再能改写播放窗口。请求级取消监控会检测 mpv 断开并取消被阻塞的源读取；DHT 状态在退出时写回 `.engine/dht.state`。
- **mpv 窗口/输入模型**：选择“mpv 只是渲染表面，XAML 独占输入”的短期方案。子窗口加 `WS_EX_NOACTIVATE` 并 `EnableWindow(false)`；关闭 mpv OSC、默认按键绑定、VO 键盘和光标输入；播放页自己提供 Space 播放/暂停、←/→ 5 秒、Esc/F11 全屏（以及视频区域的单击暂停/双击全屏处理器）。这样点击视频不会把键盘焦点带进 mpv，Page 的快捷键不再被绕过；冒烟截图确认禁用输入的子窗口仍能正常渲染 mpv 画面。
- **状态与凭证**：`LocalStore` 改为 UI 线程快照 + 单后台写者、120 ms 合并、原子替换、`state.json.bak` 回退、损坏文件保留为 `state.json.corrupt-*`、`FlushAsync` 随退出落盘；历史按 `MediaId + Season + Episode` 保留；`AppState.SchemaVersion` 起步。网盘 cookie 用 Windows DPAPI（CurrentUser + 应用 entropy）加密，旧的明文格式在首次读取时自动迁移并覆盖；`Dpapi` 是少量 P/Invoke，没有引入新 NuGet。
- **日志与测试**：`DiagnosticsLog` 把同步 `File.AppendAllText(startup.log)` 换成后台单写者、按天文件、8 MiB 轮转、14 天清理、队列上限；目录改为 `<StorageRoot>\logs\cloudtv-*.log`，不可写时落 `%TEMP%\CloudTV\logs`。新增独立 `windows/tests/ArchitectureTests`（控制台自测，无第三方包）；`run-smoke.ps1` 不再依赖被拒绝的 CIM，改用 `ProcessStartInfo` 启动，并按新日志目录抓取真实窗口截图。

### 实测结果

- `pwsh .\windows\build.ps1 -Configuration Debug`：成功，0 警告 / 0 错误。
- `dotnet run --project windows\tests\ArchitectureTests\ArchitectureTests.csproj -c Debug`：15/15（Range 206/200/503/取消/4 MiB 预读、服务端 handler 排空、客户端断开取消、Job Object 父进程退出连坐、单实例、状态迁移/坏文件回退、DPAPI 迁移/往返）。
- `pwsh .\windows\tools\run-smoke.ps1 -Output .\.tvcloud-build\smoke-final`：36/36 通过，23 张截图，最终构建 19:36:41 完成；结束后 `Get-Process CloudTv,mpv` 为空（没有再留下孤儿 mpv）。中途有一次失败暴露了真实问题：smoke 的清理函数没删新加的 `state.json.bak`，第二次运行的 `ToggleFavorite` 把上一轮残留的收藏又切掉了；`ResetSmokeProfile` 已补删 `.bak` 和 `.corrupt-*`，重跑通过。DHT 状态也在退出时成功写回 `.engine\dht.state`（清缓存后目录不存在时会先创建）。
- 评审开始时清掉了旧版留下的 3 个 Debug profile 孤儿 mpv（路径均在本项目 `profile\mpv\mpv.exe`）。

### 还没做/没有验证

- **真正沉浸式全屏**：当前全屏仍保留播放页头部和底部控制行（XAML 浮层无法盖在 `--wid` 子窗口上）；还没改成“全屏时 mpv 顶层无边框窗口 + 只用 OSC”，也没有做 libmpv render API 合成。现有方案优先修焦点与输入一致性。
- **真实键鼠/焦点回归**：本会话的桌面自动化授权请求超时，没有得到 Computer Use 的批准，所以没有用真实鼠标键盘验证“点视频 → F11/Esc”“跨 DPI 显示器 → 重新计算子窗口”等场景。窗口 style/EnableWindow 与 Page 快捷键已由代码和冒烟截图/状态验证，但真实输入这一层仍应人工或获授权的 UI 自动化补测。
- **smoke 仍在产品 `App` 里**：`*ForSmoke`、诊断命令行入口和 `Environment.Exit` 还在；独立测试宿主目前只承接了架构单测（15 项），原来的 36 项端到端流程尚未迁移。
- 未签名、自动更新、崩溃上报、Windows 11/ARM64/HDR 验证；`App` 的 `Playback` 仍是静态 service locator，页面仍是 code-behind；`PlayerPage` 已明显变薄但 view-model/完整依赖注入仍未做。这些都是后续波次，不应与已完成的生命周期/传输修复混在一起。

## 八、卸载管理（同日补充）

原来的 NSIS 脚本只有「卸载登记 + 删快捷方式 + `RMDir /r $INSTDIR`」，并没有把卸载管理做完整。本轮补上：

- 安装和卸载前先用 `taskkill /IM CloudTv.exe /T` 尝试正常关闭，等待 1.5 秒，再用 `/T /F` 兜底；这样旧版本也会被处理，文件不会因进程占用留下半套。
- 安装时写 `.cloudtv-install` 标记（旧版本目录以 `CloudTv.exe` 识别）。若用户选择的是非空、且没有 CloudTV 标记/程序文件的目录，安装直接中止，避免 `RMDir /r $INSTDIR` 删除用户原有文件；卸载时也只在标记或 `CloudTv.exe` 存在时才递归删除安装目录。
- 交互式卸载新增「是否同时删除本机用户数据」询问（默认「否」），删除目标是 `$LOCALAPPDATA\CloudTV`（历史、设置、DPAPI 会话、缓存、日志）；WebView2 可能延迟释放目录，所以会 Sleep 后重试。静默卸载 `/S` 始终保留用户数据。注册表补了 `URLInfoAbout` / `Comments`。
- 验证：用替换了 registry key 与快捷方式名的隔离测试安装器（不动真实 `D:\apps\CloudTV` 的登记与快捷方式）跑 `/S` 安装到 `.tvcloud-build\install-test`，确认文件与 `.cloudtv-install` 标记生成；再对非空目录安装，安装器以 exit 2 中止且保留了原文件；运行测试卸载器 `/S` 后测试目录被清除，`%LOCALAPPDATA%\CloudTV` 与真实安装的登记项未被改动。测试安装环境里 NSIS 的 `WriteRegStr` 返回失败（同环境用 32 位 `reg.exe` 可写，旧安装的登记项也仍在，判断是当前会话的安装器/注册表环境限制而非脚本语法），所以本轮没有重新验证「新安装器写入的登记项」；默认脚本使用与旧版相同的 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\CloudTV` 路径。
- 仍未做：签名、自动更新/回滚、卸载时清理已遗留在旧版 `%LOCALAPPDATA%` 之外的旧 `startup.log`（旧版写在 exe 目录，会随安装目录删除），以及 Windows Installer/MSIX 级的事务回滚。
