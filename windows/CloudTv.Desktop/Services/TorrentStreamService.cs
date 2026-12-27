using CloudTv.Desktop.Models;
using System.Net;
using System.Text.RegularExpressions;
using TorrentSharp.Wrap;
using TorrentSharp.Wrap.Enums;

namespace CloudTv.Desktop.Services;

public sealed record TorrentStatus(
    string Stage,
    string Message,
    double Percent = 0,
    double BytesPerSecond = 0,
    int Connections = 0,
    long DownloadedBytes = 0,
    long TotalBytes = 0,
    string? FileName = null);

/// <summary>
/// Real P2P playback backend: libtorrent (via TorrentSharp.Wrap) fetches the
/// torrent metadata, prioritises the chosen video file, and exposes its data
/// through TorrentManager.OpenFileStream (piece-deadline driven reads).
/// RangeHttpServer serves that stream to mpv over a token-protected loopback URL.
///
/// The previous MonoTorrent engine was replaced: on the same magnet and
/// network libtorrent reached multi-MB/s while MonoTorrent topped out around
/// 0.1-0.25 MB/s (its per-peer request pipeline and connection handling are
/// much weaker).
/// </summary>
public sealed class TorrentStreamService : IAsyncDisposable
{
    public static TorrentStreamService Shared { get; } = new();

    private static readonly HashSet<string> VideoExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".ts", ".m2ts", ".mpg", ".mpeg", ".wmv",
    };

    private readonly SemaphoreSlim _gate = new(1, 1);
    private TorrentClient? _client;
    private string _cacheRoot = string.Empty;
    private string? _stateFile;
    private TorrentSession? _current;
    private bool _disposed;

    internal TorrentSession? Current => _current;

    internal void ClearCurrent() => _current = null;

    public async Task<TorrentSession> StartAsync(
        MediaItem item,
        SourceCandidate source,
        int season,
        int episode,
        string cacheRoot,
        IProgress<TorrentStatus> progress,
        CancellationToken token)
    {
        if (string.IsNullOrWhiteSpace(source.InfoHash) && string.IsNullOrWhiteSpace(source.MagnetUri))
        {
            throw new InvalidOperationException("这个片源没有可用的磁力链接。");
        }

        await _gate.WaitAsync(token);
        try
        {
            if (_disposed)
            {
                throw new ObjectDisposedException(nameof(TorrentStreamService));
            }

            _cacheRoot = cacheRoot;
            var client = GetClient(cacheRoot);
            if (_current is not null)
            {
                var old = _current;
                _current = null;
                try { await old.DisposeAsync(); } catch { /* the old session is already going away */ }
            }

            var magnet = source.MagnetUri;
            if (string.IsNullOrWhiteSpace(magnet) && !string.IsNullOrWhiteSpace(source.InfoHash))
            {
                magnet = "magnet:?xt=urn:btih:" + source.InfoHash;
            }

            if (string.IsNullOrWhiteSpace(magnet))
            {
                throw new InvalidOperationException("无法解析这个片源的磁力链接。");
            }

            var hash = source.InfoHash;
            if (string.IsNullOrWhiteSpace(hash))
            {
                var match = Regex.Match(magnet, "urn:btih:([A-Za-z0-9]+)", RegexOptions.IgnoreCase);
                hash = match.Success ? match.Groups[1].Value.ToLowerInvariant() : Guid.NewGuid().ToString("N");
            }

            var workDirectory = Path.Combine(cacheRoot, "torrents", hash.ToLowerInvariant());
            Directory.CreateDirectory(workDirectory);
            App.Log($"Torrent start(engine=libtorrent) hash={hash} fileIdx={source.FileIndex?.ToString() ?? "auto"} origin={source.Origin}");

            TorrentManager? manager = null;
            RangeHttpServer? server = null;
            RangeHttpServer? backgroundServer = null;
            try
            {
                manager = client.AttachMagnet(magnet, workDirectory);
                manager.Start();

                using var metadataCts = CancellationTokenSource.CreateLinkedTokenSource(token);
                metadataCts.CancelAfter(TimeSpan.FromSeconds(60));
                var metadataTask = manager.WaitForMetadata(metadataCts.Token);
                progress.Report(Status(manager, "metadata", "正在向节点获取种子元数据…"));

                var lastLog = DateTime.UtcNow;
                while (!metadataTask.IsCompleted)
                {
                    await Task.WhenAny(metadataTask, Task.Delay(500, token));
                    token.ThrowIfCancellationRequested();
                    var live = Status(manager, "metadata", "正在向节点获取种子元数据…");
                    progress.Report(live with
                    {
                        Message = $"正在向节点获取种子元数据… 已连接 {live.Connections} 个节点",
                    });
                    if (DateTime.UtcNow - lastLog > TimeSpan.FromSeconds(15))
                    {
                        lastLog = DateTime.UtcNow;
                        App.Log($"Torrent metadata wait: conn={live.Connections} rate={live.BytesPerSecond:0}");
                    }
                }

                try
                {
                    await metadataTask;
                }
                catch (OperationCanceledException) when (!token.IsCancellationRequested)
                {
                    var live = Status(manager, "metadata", "metadata timeout");
                    App.Log($"Torrent metadata timeout: conn={live.Connections} rate={live.BytesPerSecond:0}");
                    throw new TimeoutException("获取种子元数据超时（60 秒）。可能暂时没有可用节点，点「重试」或换一个片源试试。");
                }

                token.ThrowIfCancellationRequested();
                App.Log($"Torrent metadata OK: name={manager.Info?.Metadata?.Name} files={manager.Files.Count}");
                progress.Report(Status(manager, "metadata", "已获取种子元数据，正在选择视频文件…"));

                var chosen = ChooseVideoFile(manager.Files, source.FileIndex, item.IsSeries, season, episode);
                if (chosen is null)
                {
                    throw new InvalidOperationException("这个种子里没有找到可播放的视频文件。");
                }

                var chosenIndex = chosen.Info.Index;
                var chosenPath = chosen.Path;
                var chosenSize = chosen.Info.FileSize;

                foreach (var file in manager.Files)
                {
                    file.Priority = ReferenceEquals(file, chosen) ? FileDownloadPriority.High : FileDownloadPriority.DoNotDownload;
                }

                progress.Report(Status(manager, "file", $"正在准备文件：{Path.GetFileName(chosen.Path)}"));

                var pieceMap = manager.MapFileRange(chosenIndex, 0, 1);
                var tailPiece = manager.MapFileRange(chosenIndex, Math.Max(0, chosenSize - 1), 1).Piece;
                App.Log($"Torrent layout: pieces={manager.PieceCount} chosen={chosen.Info.Name} size={chosenSize} firstPiece={pieceMap.Piece} tailPiece={tailPiece} pieceLen={pieceMap.Length}");

                // Setting File.Priority is asynchronous in libtorrent: when the disk
                // thread finishes applying it, torrent::update_piece_priorities()
                // rewrites every piece priority from the file priorities — which would
                // wipe a window set too early. Wait until it lands before applying ours.
                for (var attempt = 0; attempt < 60; attempt++)
                {
                    try
                    {
                        if (manager.GetPiecePriority(pieceMap.Piece) == FileDownloadPriority.High)
                        {
                            break;
                        }
                    }
                    catch
                    {
                        break;
                    }

                    await Task.Delay(50, token);
                }

                var scheduler = new TorrentReadScheduler(
                    manager, chosenIndex, pieceMap.Piece, tailPiece, chosenSize);
                App.Log($"TorrentReadScheduler ready: first={pieceMap.Piece} window={scheduler.WindowPieces}");

                var managerForStream = manager;
                Stream OpenScheduledStream(RangeRequest range, TorrentReaderKind kind)
                {
                    var readerId = scheduler.Register(range, kind);
                    try
                    {
                        var inner = managerForStream.OpenFileStream(chosenIndex, TimeSpan.FromMinutes(10));
                        return new PositionTrackingStream(
                            inner,
                            position => scheduler.Report(readerId, position),
                            () => scheduler.Release(readerId));
                    }
                    catch
                    {
                        scheduler.Release(readerId);
                        throw;
                    }
                }

                server = new RangeHttpServer(
                    (range, _) => Task.FromResult(OpenScheduledStream(
                        range,
                        range.EndExclusive - range.Start <= 2 * 1024 * 1024
                            ? TorrentReaderKind.Probe
                            : TorrentReaderKind.Playback)),
                    chosenSize,
                    chosenPath);
                // Audio alignment runs its own mpv from offset 0. It gets a
                // separate URL/server so those reads are Background readers and
                // can never move the playback window.
                backgroundServer = new RangeHttpServer(
                    (range, _) => Task.FromResult(OpenScheduledStream(range, TorrentReaderKind.Background)),
                    chosenSize,
                    chosenPath);

                var session = new TorrentSession(
                    this, client, manager, chosenPath, chosenSize, server, backgroundServer);
                _current = session;
                manager = null;
                server = null;
                backgroundServer = null;

                _ = TraceStartupAsync(session.Manager, DateTime.UtcNow);
                progress.Report(session.Snapshot("ready", "片源已就绪，正在启动播放器…"));
                return session;
            }
            catch
            {
                if (server is not null)
                {
                    try { await server.DisposeAsync(); } catch { }
                }

                if (backgroundServer is not null)
                {
                    try { await backgroundServer.DisposeAsync(); } catch { }
                }

                if (manager is not null)
                {
                    try { manager.Stop(); } catch { }
                    try { client.DetachTorrent(manager); } catch { }
                }

                throw;
            }
        }
        finally
        {
            _gate.Release();
        }
    }

    private TorrentClient GetClient(string cacheRoot)
    {
        if (_client is not null)
        {
            return _client;
        }

        var engineCache = Path.Combine(cacheRoot, ".engine");
        Directory.CreateDirectory(engineCache);
        var stateFile = Path.Combine(engineCache, "dht.state");
        _stateFile = stateFile;
        byte[]? state = null;
        try
        {
            if (File.Exists(stateFile) && new FileInfo(stateFile).Length > 0)
            {
                state = File.ReadAllBytes(stateFile);
            }
        }
        catch
        {
        }

        _client = new TorrentClient(options =>
        {
            options
                .Network(net => net.ListenOn(IPAddress.Any, 6881))
                .Discovery(discovery => discovery.Dht(true, null).Lsd())
                .Limits(limits => limits.Connections(500).Upload(512 * 1024))
                .Notifications(notifications => notifications.Categories(
                    NotificationCategories.Status | NotificationCategories.Storage | NotificationCategories.Tracker))
                .Storage(storage => storage.DefaultDownloadPath(cacheRoot));
            if (state is not null)
            {
                options.State(state);
            }
        });

        try
        {
            var fresh = _client.GetState();
            if (fresh.Length > 0)
            {
                File.WriteAllBytes(stateFile, fresh);
            }
        }
        catch
        {
        }

        return _client;
    }

    /// <summary>Startup diagnostics: peers, unchoked count, rate for the first minute.</summary>
    private static async Task TraceStartupAsync(TorrentManager manager, DateTime started)
    {
        var lastSummary = 0;
        for (var tick = 0; tick < 60; tick++)
        {
            await Task.Delay(1000);
            try
            {
                var s = manager.GetCurrentStatus();
                if (s.State is TorrentState.Finished or TorrentState.Errored)
                {
                    return;
                }

                var elapsed = (int)(DateTime.UtcNow - started).TotalSeconds;
                if (elapsed - lastSummary >= 5)
                {
                    lastSummary = elapsed;
                    App.Log($"TorrentPeers t={elapsed}s state={s.State} conn={s.PeerCount} seeds={s.SeedCount} rate={s.DownloadRate / 1024}KB/s progress={s.Progress * 100:0.00}%");
                }
            }
            catch
            {
                return;
            }
        }
    }

    private static TorrentManagerFile? ChooseVideoFile(
        IReadOnlyList<TorrentManagerFile> files,
        int? fileIndex,
        bool isSeries,
        int season,
        int episode)
    {
        if (fileIndex is >= 0 && fileIndex.Value < files.Count)
        {
            var hinted = files[fileIndex.Value];
            if (hinted.Info.FileSize >= 5 * 1024 * 1024 && IsVideo(hinted.Path))
            {
                return hinted;
            }
        }

        var videos = files
            .Where(file => file.Info.FileSize >= 5 * 1024 * 1024 && IsVideo(file.Path))
            .ToList();

        if (isSeries)
        {
            var episodePattern = $@"(?i)(?:s0*{season}[ ._\-]*e0*{episode}(?!\d)|(?:^|[^0-9]){season}x0*{episode}(?!\d))";
            var matching = videos.FirstOrDefault(file =>
                Regex.IsMatch(Path.GetFileName(file.Path), episodePattern));
            if (matching is not null)
            {
                return matching;
            }
        }

        return videos
            .Where(file => !Regex.IsMatch(file.Path, @"(?i)(?:^|[.\s_\-\[\(])(trailer|teaser|sample)(?:[.\s_\]\)\-]|$)"))
            .OrderByDescending(file => file.Info.FileSize)
            .FirstOrDefault()
            ?? videos.OrderByDescending(file => file.Info.FileSize).FirstOrDefault();
    }

    private static bool IsVideo(string path) => VideoExtensions.Contains(Path.GetExtension(path));

    internal static TorrentStatus Status(TorrentManager manager, string stage, string message)
    {
        double percent = 0;
        double rate = 0;
        long downloaded = 0;
        var connections = 0;
        try
        {
            var s = manager.GetCurrentStatus();
            percent = s.Progress * 100;
            rate = s.DownloadRate;
            downloaded = s.BytesDownloaded;
            connections = s.PeerCount;
        }
        catch
        {
            // The manager may be shutting down while a progress report is in flight.
        }

        return new TorrentStatus(stage, message, percent, rate, connections, downloaded);
    }

    internal async Task ReleaseAsync(TorrentManager manager)
    {
        if (_client is null)
        {
            return;
        }

        try
        {
            _client.DetachTorrent(manager);
        }
        catch
        {
            // Removal is best-effort; the session is already stopped.
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (_disposed)
        {
            return;
        }

        _disposed = true;
        if (_current is not null)
        {
            try { await _current.DisposeAsync(); } catch { }
            _current = null;
        }

        if (_client is not null)
        {
            if (_stateFile is not null)
            {
                try
                {
                    var state = _client.GetState();
                    if (state.Length > 0)
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(_stateFile)!);
                        File.WriteAllBytes(_stateFile, state);
                    }
                }
                catch (Exception ex)
                {
                    App.Log("Saving DHT state failed: " + ex.Message);
                }
            }

            try { _client.Dispose(); } catch { }
            _client = null;
        }
    }
}

public sealed class TorrentSession : IAsyncDisposable
{
    private readonly TorrentStreamService _owner;
    private readonly TorrentClient _client;
    private readonly TorrentManager _manager;
    private readonly RangeHttpServer _server;
    private readonly RangeHttpServer? _backgroundServer;
    private int _disposed;
    private volatile TorrentStatus _live = new("playing", "正在连接 P2P 节点…");
    private readonly Timer _statsTimer;

    internal TorrentSession(
        TorrentStreamService owner,
        TorrentClient client,
        TorrentManager manager,
        string fileName,
        long fileLength,
        RangeHttpServer server,
        RangeHttpServer? backgroundServer = null)
    {
        _owner = owner;
        _client = client;
        _manager = manager;
        FileName = fileName;
        FileLength = fileLength;
        _server = server;
        _backgroundServer = backgroundServer;
        Url = server.Url;
        BackgroundUrl = backgroundServer?.Url ?? server.Url;
        // Poll libtorrent on a background timer; the UI thread only reads the
        // cached value. Calling into the native session from the UI thread while
        // stream reads are in flight risked blocking the dispatcher.
        _statsTimer = new Timer(_ => RefreshLive(), null, 500, 500);
    }

    internal TorrentManager Manager => _manager;

    public string Url { get; }
    /// <summary>Separate low-priority URL for audio alignment (never moves the playback window).</summary>
    public string BackgroundUrl { get; }
    public string FileName { get; }
    public long FileLength { get; }

    public TorrentStatus Snapshot(string stage = "playing", string? message = null)
    {
        var status = _live;
        // With the sliding piece window only a few pieces are "wanted" at a
        // time, so libtorrent's own progress fraction would jump around. Show
        // downloaded-payload / file-size instead: "缓存 X%".
        var percent = FileLength > 0
            ? Math.Min(100.0, status.DownloadedBytes * 100.0 / FileLength)
            : status.Percent;
        return status with
        {
            Stage = stage,
            Message = message ?? status.Message,
            Percent = percent,
            TotalBytes = FileLength,
            FileName = Path.GetFileName(FileName),
        };
    }

    private void RefreshLive()
    {
        if (Volatile.Read(ref _disposed) != 0)
        {
            return;
        }

        try
        {
            _live = TorrentStreamService.Status(_manager, "playing", "正在播放（P2P 边下边播）");
        }
        catch
        {
            // The session may be tearing down.
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
        {
            return;
        }

        try
        {
            var primaryStop = _server.DisposeAsync().AsTask();
            var backgroundStop = _backgroundServer?.DisposeAsync().AsTask() ?? Task.CompletedTask;
            await Task.WhenAll(primaryStop, backgroundStop);
        }
        catch
        {
        }

        try { await _statsTimer.DisposeAsync(); } catch { }
        try { _manager.Stop(); } catch { }
        await _owner.ReleaseAsync(_manager);
        if (ReferenceEquals(_owner.Current, this))
        {
            _owner.ClearCurrent();
        }
    }
}
