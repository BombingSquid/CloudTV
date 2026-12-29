using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

public enum PlaybackSessionState
{
    Created,
    Starting,
    Ready,
    Failed,
    Stopping,
    Stopped,
}

public readonly record struct PlaybackSurfaceBounds(int X, int Y, int Width, int Height);

public sealed record PlaybackOptions(
    bool HardwareDecoding,
    bool AutoPlay,
    double PlaybackSpeed,
    double PlaybackVolume,
    double ResumeSeconds);

/// <summary>UI-facing stage update; null fields leave the page's text unchanged.</summary>
public sealed record PlaybackStageUpdate(
    string? LoadingTitle = null,
    string? LoadingDetail = null,
    string? StatusText = null,
    string? FileName = null);

/// <summary>
/// One playback attempt: owns the torrent or cloud source, the local Range
/// server and the mpv session. The page renders it; PlaybackManager serialises
/// Begin / End across page lifetimes. StartAsync returns once mpv is ready to
/// buffer (not necessarily after the first frame). StopAsync is idempotent and
/// awaits the in-flight start and all cleanup.
/// </summary>
public sealed class PlaybackSession : IAsyncDisposable
{
    private readonly CancellationTokenSource _cts = new();
    private readonly SemaphoreSlim _cleanupGate = new(1, 1);
    private readonly string _storageRoot;
    private readonly IntPtr _parentWindow;
    private readonly Func<CancellationToken, Task<PlaybackSurfaceBounds?>> _waitForSurface;
    private readonly PlaybackOptions _options;
    private Task? _runTask;
    private int _started;

    public PlaybackSession(
        PlaybackStartRequest request,
        string storageRoot,
        IntPtr parentWindow,
        Func<CancellationToken, Task<PlaybackSurfaceBounds?>> waitForSurface,
        PlaybackOptions options)
    {
        Request = request ?? throw new ArgumentNullException(nameof(request));
        _storageRoot = storageRoot ?? throw new ArgumentNullException(nameof(storageRoot));
        _parentWindow = parentWindow;
        _waitForSurface = waitForSurface ?? throw new ArgumentNullException(nameof(waitForSurface));
        _options = options ?? throw new ArgumentNullException(nameof(options));
    }

    public PlaybackStartRequest Request { get; }
    public PlaybackSessionState State { get; private set; } = PlaybackSessionState.Created;
    public CancellationToken CancellationToken => _cts.Token;
    public MpvPlaybackSession? Player { get; private set; }
    public TorrentSession? Torrent { get; private set; }
    public RangeHttpServer? CloudServer { get; private set; }
    public string? MediaUrl { get; private set; }
    /// <summary>Low-priority URL for background audio analysis; same as MediaUrl for cloud sources.</summary>
    public string? BackgroundMediaUrl { get; private set; }
    public string? FileName { get; private set; }

    public Task StartAsync(
        IProgress<TorrentStatus>? torrentProgress,
        IProgress<PlaybackStageUpdate>? stageProgress)
    {
        if (Interlocked.Exchange(ref _started, 1) != 0)
        {
            throw new InvalidOperationException("PlaybackSession 只能启动一次。");
        }

        State = PlaybackSessionState.Starting;
        var run = RunStartAsync(torrentProgress, stageProgress);
        _runTask = run;
        return run;
    }

    private async Task RunStartAsync(
        IProgress<TorrentStatus>? torrentProgress,
        IProgress<PlaybackStageUpdate>? stageProgress)
    {
        try
        {
            await StartCoreAsync(torrentProgress, stageProgress);
            State = PlaybackSessionState.Ready;
        }
        catch (OperationCanceledException)
        {
            await CleanupAsync();
            State = PlaybackSessionState.Stopped;
            throw;
        }
        catch
        {
            await CleanupAsync();
            State = PlaybackSessionState.Failed;
            throw;
        }
    }

    private Task StartCoreAsync(
        IProgress<TorrentStatus>? torrentProgress,
        IProgress<PlaybackStageUpdate>? stageProgress)
    {
        if (!string.IsNullOrWhiteSpace(Request.CloudUrl))
        {
            return StartCloudAsync(stageProgress);
        }

        return StartTorrentAsync(torrentProgress, stageProgress);
    }

    private async Task StartTorrentAsync(
        IProgress<TorrentStatus>? torrentProgress,
        IProgress<PlaybackStageUpdate>? stageProgress)
    {
        var token = _cts.Token;
        var session = await TorrentStreamService.Shared.StartAsync(
            Request.Media,
            Request.Source,
            Request.Season,
            Request.Episode,
            _storageRoot,
            torrentProgress ?? NullProgress<TorrentStatus>.Instance,
            token);
        Torrent = session;
        token.ThrowIfCancellationRequested();
        MediaUrl = session.Url;
        BackgroundMediaUrl = session.BackgroundUrl;
        FileName = Path.GetFileName(session.FileName);
        stageProgress?.Report(new PlaybackStageUpdate(
            LoadingTitle: "正在启动播放器…",
            LoadingDetail: $"文件：{FileName}\n正在启动 mpv 并读取片源…"));

        await StartPlayerAsync(null, stageProgress, token);
    }

    private async Task StartCloudAsync(IProgress<PlaybackStageUpdate>? stageProgress)
    {
        var token = _cts.Token;
        var fileName = Request.Source.FileName;
        var providerLabel = Request.Source.ProviderName;
        FileName = Path.GetFileName(fileName);
        stageProgress?.Report(new PlaybackStageUpdate(
            LoadingTitle: "正在启动播放器…",
            LoadingDetail: $"文件：{FileName}\n正在使用{providerLabel}会话打开播放地址…",
            StatusText: $"{providerLabel} · 正在连接播放地址…",
            FileName: FileName));

        if (Request.CloudLength <= 0 || Request.Source.ProviderId != "quark" ||
            !Uri.TryCreate(Request.CloudUrl, UriKind.Absolute, out var url) || !QuarkHosts.IsMedia(url))
        {
            throw new InvalidOperationException("网盘播放地址或文件大小无效，请重新选择片源。");
        }

        var cookie = CloudCredentialStore.Get()
                     ?? throw new InvalidOperationException("网盘登录会话已失效，请重新扫码登录。");
        var link = new CloudMediaLink(url.AbsoluteUri, async cancellation =>
        {
            var fileId = Request.Source.Id["quark-".Length..];
            var fresh = await QuarkAccountService.ResolveSavedFileAsync(fileId, cancellation);
            if (fresh.Size > 0 && fresh.Size != Request.CloudLength)
            {
                throw new IOException("网盘文件已变化，请重新选择片源。");
            }

            return fresh.Url;
        });
        CloudServer = new RangeHttpServer(
            _ => Task.FromResult<Stream>(new HttpRangeStream(
                link.Current, Request.CloudLength, cookie, "https://pan.quark.cn/",
                QuarkAccountService.UserAgent, link.RefreshAsync)),
            Request.CloudLength,
            fileName);
        token.ThrowIfCancellationRequested();
        MediaUrl = CloudServer.Url;
        BackgroundMediaUrl = CloudServer.Url;
        stageProgress?.Report(new PlaybackStageUpdate(
            LoadingDetail: $"文件：{FileName}\n正在通过本机中转读取{providerLabel}片源…"));
        await StartPlayerAsync(providerLabel, stageProgress, token);
    }

    private async Task StartPlayerAsync(
        string? providerLabel,
        IProgress<PlaybackStageUpdate>? stageProgress,
        CancellationToken token)
    {
        if (MediaUrl is null || FileName is null)
        {
            throw new InvalidOperationException("片源地址还没有准备好。");
        }

        var bounds = await WaitForSurfaceAsync(token);
        MpvPlaybackSession? mpv = null;
        try
        {
            mpv = await MpvPlaybackSession.StartAsync(
                _parentWindow,
                bounds.X,
                bounds.Y,
                bounds.Width,
                bounds.Height,
                MediaUrl,
                _options,
                token);
            token.ThrowIfCancellationRequested();

            Player = mpv;
            mpv = null;
        }
        finally
        {
            if (mpv is not null)
            {
                try { await mpv.DisposeAsync(); } catch { }
            }
        }

        stageProgress?.Report(new PlaybackStageUpdate(
            LoadingTitle: "正在缓冲画面…",
            LoadingDetail: providerLabel is null
                ? $"文件：{FileName}\nmpv 正在读取片源，请稍候…"
                : $"文件：{FileName}\nmpv 正在读取{providerLabel}片源，请稍候…"));
    }

    private async Task<PlaybackSurfaceBounds> WaitForSurfaceAsync(CancellationToken token)
    {
        var bounds = await _waitForSurface(token);
        return bounds ?? throw new InvalidOperationException("播放器区域还没有准备好。");
    }

    /// <summary>
    /// Cancel setup, wait for the setup task, then dispose everything it may
    /// have published. Safe to call repeatedly and before StartAsync.
    /// </summary>
    public async Task StopAsync()
    {
        if (State is PlaybackSessionState.Created or PlaybackSessionState.Starting or PlaybackSessionState.Ready or PlaybackSessionState.Failed)
        {
            State = PlaybackSessionState.Stopping;
        }

        try { _cts.Cancel(); } catch (ObjectDisposedException) { }

        var run = _runTask;
        if (run is not null && !run.IsCompleted)
        {
            try { await run; } catch { }
        }

        await CleanupAsync();
        State = PlaybackSessionState.Stopped;
    }

    private async Task CleanupAsync()
    {
        await _cleanupGate.WaitAsync();
        try
        {
            var player = Player;
            Player = null;
            if (player is not null)
            {
                try { await player.DisposeAsync(); } catch (Exception ex) { App.Log("Playback cleanup mpv: " + ex.GetType().Name); }
            }

            var torrent = Torrent;
            Torrent = null;
            if (torrent is not null)
            {
                try { await torrent.DisposeAsync(); } catch (Exception ex) { App.Log("Playback cleanup torrent: " + ex.GetType().Name); }
            }

            var direct = CloudServer;
            CloudServer = null;
            if (direct is not null)
            {
                try { await direct.DisposeAsync(); } catch (Exception ex) { App.Log("Playback cleanup range server: " + ex.GetType().Name); }
            }

            MediaUrl = null;
            BackgroundMediaUrl = null;
        }
        finally
        {
            _cleanupGate.Release();
        }
    }

    public async ValueTask DisposeAsync()
    {
        await StopAsync();
    }

    private sealed class NullProgress<T> : IProgress<T>
    {
        public static readonly NullProgress<T> Instance = new();
        public void Report(T value) { }
    }
}
