using CloudTv.Desktop.Services;
using CloudTv.Desktop.Models;
using CloudTv.Desktop.Pages;
using Microsoft.UI.Xaml;
using System.Runtime.InteropServices;

namespace CloudTv.Desktop;

public partial class App : Application
{
    public static MainWindow Shell { get; private set; } = null!;
    public static Catalog Catalog { get; private set; } = null!;
    public static LocalStore Store { get; private set; } = null!;
    public static OnlineCatalog Online { get; private set; } = null!;
    public static PlaybackManager Playback { get; private set; } = null!;
    public static string StorageRoot { get; private set; } = null!;
    public static bool IsSmoke { get; private set; }
    public static string? SmokeOutput { get; private set; }
    private static CloudLoginWindow? _standaloneLoginWindow;
    private static SingleInstanceGuard? _instanceGuard;
    private static Task? _shutdownTask;

    public App()
    {
        Log("App ctor before InitializeComponent");
        InitializeComponent();
        Log("App ctor after InitializeComponent");
        UnhandledException += (_, e) =>
        {
            Log("UnhandledException: " + e.Exception);
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        Log("OnLaunched enter");
        try
        {
            Launch();
            Log("OnLaunched completed");
        }
        catch (Exception ex)
        {
            Log("OnLaunched exception: " + ex);
            throw;
        }
    }

    private static void Launch()
    {
        var commandLine = Environment.GetCommandLineArgs();
        var smokeIndex = Array.IndexOf(commandLine, "--smoke");
        IsSmoke = smokeIndex >= 0;
        if (IsSmoke)
        {
            SmokeOutput = smokeIndex + 1 < commandLine.Length && !commandLine[smokeIndex + 1].StartsWith("--")
                ? commandLine[smokeIndex + 1]
                : Path.Combine(AppContext.BaseDirectory, "smoke-output");
        }

        var localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var profileDirectory = IsSmoke
            ? Path.Combine(localAppData, "CloudTV", "smoke")
            : Path.Combine(localAppData, "CloudTV");
        var fallbackProfile = Path.Combine(AppContext.BaseDirectory, IsSmoke ? "smoke-profile" : "profile");

        _instanceGuard = SingleInstanceGuard.TryAcquire(IsSmoke ? "smoke" : "main");
        if (_instanceGuard is null)
        {
            MessageBoxW(IntPtr.Zero, "CloudTV 已经在运行。请切换到已打开的窗口。", "CloudTV", 0x00000040 | 0x00010000);
            Environment.Exit(0);
            return;
        }

        if (IsSmoke)
        {
            ResetSmokeProfile(profileDirectory);
            ResetSmokeProfile(fallbackProfile);
        }

        Catalog = Catalog.Load();
        string storageRoot;
        try
        {
            Directory.CreateDirectory(profileDirectory);
            var probe = Path.Combine(profileDirectory, ".write-probe-" + Environment.ProcessId);
            File.WriteAllText(probe, "ok");
            File.Delete(probe);
            storageRoot = profileDirectory;
        }
        catch (Exception ex) when (ex is UnauthorizedAccessException or IOException)
        {
            Log("Profile directory unavailable, using a local fallback: " + ex.Message);
            Directory.CreateDirectory(fallbackProfile);
            storageRoot = fallbackProfile;
        }

        StorageRoot = storageRoot;
        DiagnosticsLog.SetDirectory(Path.Combine(storageRoot, "logs"));
        Store = new LocalStore(storageRoot);
        Online = new OnlineCatalog(Catalog, Path.Combine(storageRoot, "online-cache.json"));
        Playback = new PlaybackManager();
        Log("Catalog and store loaded");

        if (commandLine.Contains("--quark-verify"))
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(RunQuarkVerifyAsync);
            return;
        }

        if (commandLine.Contains("--quark-play-verify"))
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(RunQuarkPlayVerifyAsync);
            return;
        }

        var torrentPlayIndex = Array.IndexOf(commandLine, "--torrent-play-verify");
        if (torrentPlayIndex >= 0 && torrentPlayIndex + 1 < commandLine.Length)
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(() => RunTorrentPlayVerifyAsync(commandLine[torrentPlayIndex + 1]));
            return;
        }

        var baiduVerifyIndex = Array.IndexOf(commandLine, "--baidu-verify");
        if (baiduVerifyIndex >= 0 && baiduVerifyIndex + 2 < commandLine.Length)
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(() => RunBaiduVerifyAsync(commandLine[baiduVerifyIndex + 1], commandLine[baiduVerifyIndex + 2]));
            return;
        }

        var baiduPlayIndex = Array.IndexOf(commandLine, "--baidu-play-verify");
        if (baiduPlayIndex >= 0 && baiduPlayIndex + 2 < commandLine.Length)
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(() => RunBaiduPlayVerifyAsync(commandLine[baiduPlayIndex + 1], commandLine[baiduPlayIndex + 2]));
            return;
        }

        var pansouWebIndex = Array.IndexOf(commandLine, "--pansou-web-verify");
        if (pansouWebIndex >= 0 && pansouWebIndex + 1 < commandLine.Length)
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(async () =>
            {
                try
                {
                    var shares = await PanSouShareService.SearchAsync(
                        new MediaItem { Title = commandLine[pansouWebIndex + 1] },
                        new AppSettings(),
                        StorageRoot);
                    App.Log($"PansouWebVerify count={shares.Count} baidu={shares.Count(share => share.Provider == "baidu")}");
                    var first = shares.FirstOrDefault(share => share.Provider == "baidu");
                    if (first is not null)
                    {
                        App.Log($"PansouWebVerify firstHost={new Uri(first.Url).Host} pwd={(first.Password.Length > 0)} note={first.Note}");
                    }
                }
                catch (Exception ex)
                {
                    App.Log("PansouWebVerify FAILED " + ex);
                }
                finally
                {
                    Environment.Exit(0);
                }
            });
            return;
        }

        var alignVerifyIndex = Array.IndexOf(commandLine, "--subtitle-align-verify");
        if (alignVerifyIndex >= 0 && alignVerifyIndex + 2 < commandLine.Length)
        {
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = RunSubtitleAlignVerifyAsync(commandLine[alignVerifyIndex + 1], commandLine[alignVerifyIndex + 2]);
            return;
        }

        var cloudLoginIndex = Array.IndexOf(commandLine, "--cloud-login");
        if (cloudLoginIndex >= 0 && cloudLoginIndex + 1 < commandLine.Length)
        {
            _standaloneLoginWindow = new CloudLoginWindow(commandLine[cloudLoginIndex + 1]);
            _standaloneLoginWindow.Activate();
            return;
        }

        var torrentTestIndex = Array.IndexOf(commandLine, "--torrent-test");
        if (torrentTestIndex >= 0 && torrentTestIndex + 2 < commandLine.Length)
        {
            var magnet = commandLine[torrentTestIndex + 1];
            var logPath = commandLine[torrentTestIndex + 2];
            Shell = new MainWindow();
            Shell.Activate();
            Shell.Navigate("home");
            _ = Task.Run(async () =>
            {
                await Task.Delay(2500);
                await TorrentDiagnostics.RunAsync(magnet, logPath);
            });
            return;
        }

        Shell = new MainWindow();
        Log("MainWindow constructed");
        Shell.Activate();
        Log("Window activated");
        Shell.Navigate("home");
        Log("Navigated home");

        if (IsSmoke && SmokeOutput is not null)
        {
            _ = RunSmokeAsync();
        }
    }

    /// <summary>
    /// Stops the active playback and long-lived services without blocking the UI
    /// thread. MainWindow's AppWindow.Closing handler awaits this before it
    /// lets the window close.
    /// </summary>
    public static Task ShutdownAsync()
    {
        if (_shutdownTask is not null)
        {
            return _shutdownTask;
        }

        var completion = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _shutdownTask = completion.Task;
        _ = CompleteShutdownAsync(completion);
        return _shutdownTask;
    }

    private static async Task CompleteShutdownAsync(TaskCompletionSource completion)
    {
        try
        {
            if (Shell?.RootFrameControl.Content is PlayerPage player)
            {
                try
                {
                    await player.ShutdownAsync().WaitAsync(TimeSpan.FromSeconds(8));
                }
                catch (Exception ex)
                {
                    Log("Shutdown player cleanup failed: " + ex.Message);
                }
            }

            try
            {
                await Playback.DisposeAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(4));
            }
            catch (Exception ex)
            {
                Log("Shutdown playback manager cleanup failed: " + ex.Message);
            }

            try
            {
                await TorrentStreamService.Shared.DisposeAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(4));
            }
            catch (Exception ex)
            {
                Log("Shutdown torrent cleanup failed: " + ex.Message);
            }

            try
            {
                await Store.FlushAsync().WaitAsync(TimeSpan.FromSeconds(2));
            }
            catch (Exception ex)
            {
                Log("Shutdown state flush failed: " + ex.Message);
            }

            await DiagnosticsLog.FlushAsync(TimeSpan.FromSeconds(1));
        }
        finally
        {
            completion.TrySetResult();
        }
    }

    private static void ResetSmokeProfile(string directory)
    {
        try
        {
            if (!Directory.Exists(directory))
            {
                return;
            }

            foreach (var file in new[]
                     {
                         "state.json", "state.json.tmp", "state.json.bak",
                         "online-cache.json", "online-cache.json.tmp",
                     })
            {
                var path = Path.Combine(directory, file);
                if (File.Exists(path))
                {
                    File.Delete(path);
                }
            }

            foreach (var stale in Directory.EnumerateFiles(directory, "state.json.corrupt-*"))
            {
                File.Delete(stale);
            }

            foreach (var folder in new[] { "torrents", ".engine" })
            {
                var path = Path.Combine(directory, folder);
                if (Directory.Exists(path))
                {
                    Directory.Delete(path, recursive: true);
                }
            }
        }
        catch
        {
            // A stale smoke profile is harmless; the new run overwrites it.
        }
    }

    private static async Task RunQuarkVerifyAsync()
    {
        try
        {
            App.Log("QuarkVerify start");
            var share = new CloudShare
            {
                Provider = "quark",
                Url = "https://pan.quark.cn/s/23a0174e7eb9",
                Note = "QuarkVerify Interstellar",
            };
            var files = await CloudShareService.ListFilesAsync(share);
            var file = files.OrderByDescending(item => item.Size).First();
            var playback = await QuarkAccountService.PreparePlaybackAsync(share, file);
            App.Log($"QuarkVerify transfer OK reused={playback.ReusedExisting} file={file.Name} size={file.Size} urlHost={new Uri(playback.Url).Host}");
            using var client = new System.Net.Http.HttpClient();
            using var request = new System.Net.Http.HttpRequestMessage(System.Net.Http.HttpMethod.Get, playback.Url);
            request.Headers.TryAddWithoutValidation("Range", "bytes=0-1023");
            request.Headers.TryAddWithoutValidation("Referer", "https://pan.quark.cn/");
            var session = CloudCredentialStore.Get("quark");
            if (session is not null)
            {
                request.Headers.TryAddWithoutValidation("Cookie", session.Cookie);
            }

            using var response = await client.SendAsync(request);
            var bytes = await response.Content.ReadAsByteArrayAsync();
            App.Log($"QuarkVerify HTTP={(int)response.StatusCode} bytes={bytes.Length} magic={Convert.ToHexString(bytes.Take(4).ToArray())}");
        }
        catch (Exception ex)
        {
            App.Log("QuarkVerify FAILED " + ex);
        }
        finally
        {
            Environment.Exit(0);
        }
    }

    private static async Task RunBaiduVerifyAsync(string url, string password)
    {
        try
        {
            App.Log("BaiduVerify start");
            var share = new CloudShare { Provider = "baidu", Url = url, Password = password, Note = "BaiduVerify" };
            var files = await CloudShareService.ListFilesAsync(share);
            var first = files.FirstOrDefault();
            App.Log($"BaiduVerify files={files.Count} first={first?.Name} size={first?.Size}");
            if (first is not null)
            {
                App.Log($"BaiduVerify path={first.Path} fid={first.Fid} kind={first.Kind}");
            }
        }
        catch (Exception ex)
        {
            App.Log("BaiduVerify FAILED " + ex);
        }
        finally
        {
            Environment.Exit(0);
        }
    }

    private static async Task RunSubtitleAlignVerifyAsync(string mediaPath, string subtitlePath)
    {
        try
        {
            App.Log("AlignVerify start");
            var result = await SubtitleAlignmentService.AlignAsync(mediaPath, subtitlePath, 0, StorageRoot);
            App.Log($"AlignVerify success={result.Success} shift={result.ShiftSeconds:0.00} confidence={result.Confidence:0.000} msg={result.Message}");
        }
        catch (Exception ex)
        {
            App.Log("AlignVerify FAILED " + ex);
        }
        finally
        {
            Environment.Exit(0);
        }
    }

    private static async Task RunBaiduPlayVerifyAsync(string url, string password)
    {
        try
        {
            App.Log("BaiduPlayVerify start");
            var share = new CloudShare { Provider = "baidu", Url = url, Password = password, Note = "BaiduPlayVerify" };
            var files = await CloudShareService.ListFilesAsync(share);
            var file = files.FirstOrDefault(item => item.Name.Contains("S01E02", StringComparison.Ordinal)) ?? files.FirstOrDefault()
                       ?? throw new InvalidOperationException("分享里没有可播放视频。");
            var playback = await BaiduAccountService.PreparePlaybackAsync(share, file);
            App.Log($"BaiduPlayVerify prep host={new Uri(playback.Url).Host} size={playback.Size} reused={playback.ReusedExisting}");
            var media = Catalog.Find("interstellar") ?? new MediaItem
            {
                Id = "interstellar", ImdbId = "tt0816692", Title = "星际穿越", OriginalTitle = "Interstellar", Year = 2014,
            };
            var source = new SourceCandidate
            {
                Id = "baidu-" + playback.FileId,
                ProviderId = "baidu",
                ProviderName = "百度网盘",
                ProviderGlyph = "百",
                ProviderColor = "#2932E1",
                FileName = playback.FileName,
                Tags = ["网盘", "已转存"],
                SizeText = file.SizeText,
                Audio = "音轨由播放器读取",
                Subtitle = "可加载字幕",
                Score = 0,
                Origin = "百度网盘",
            };
            var request = new PlaybackStartRequest(
                media, source, 0, 0, playback.Url, playback.FileName, DirectLength: playback.Size);
            await RunOnUiAsync(() => Shell.Navigate("player", request));
            var state = "no PlayerPage";
            for (var attempt = 0; attempt < 160; attempt++)
            {
                await Task.Delay(500);
                var snapshot = await SnapshotPlayerAsync();
                if (snapshot.Playing)
                {
                    state = $"playing pos={snapshot.Position:0.0}s duration={snapshot.Duration:0.0}s";
                    break;
                }

                if (snapshot.Error is not null)
                {
                    state = "error: " + snapshot.Error;
                    break;
                }
            }

            App.Log("BaiduPlayVerify " + state);
            if (state.StartsWith("playing", StringComparison.Ordinal))
            {
                await Task.Delay(3500);
                var later = await SnapshotPlayerAsync();
                App.Log($"BaiduPlayVerify later pos={later.Position:0.0}s duration={later.Duration:0.0}s");
            }
        }
        catch (Exception ex)
        {
            App.Log("BaiduPlayVerify FAILED " + ex);
        }
        finally
        {
            Environment.Exit(0);
        }
    }

    private static async Task RunQuarkPlayVerifyAsync()
    {
        try
        {
            App.Log("QuarkPlayVerify start");
            var share = new CloudShare
            {
                Provider = "quark",
                Url = "https://pan.quark.cn/s/23a0174e7eb9",
                Note = "QuarkPlayVerify Interstellar",
            };
            var files = await CloudShareService.ListFilesAsync(share);
            var file = files.OrderByDescending(item => item.Size).First();
            var playback = await QuarkAccountService.PreparePlaybackAsync(share, file);
            var media = Catalog.Find("interstellar") ?? new MediaItem
            {
                Id = "interstellar",
                ImdbId = "tt0816692",
                Title = "星际穿越",
                OriginalTitle = "Interstellar",
                Year = 2014,
            };
            var source = new SourceCandidate
            {
                Id = "quark-" + playback.FileId,
                ProviderId = "quark",
                ProviderName = "夸克网盘",
                ProviderGlyph = "夸",
                ProviderColor = "#0E9F8A",
                FileName = playback.FileName,
                Tags = ["网盘", "已转存"],
                SizeText = file.SizeText,
                Audio = "音轨由播放器读取",
                Subtitle = "可加载字幕",
                Score = 0,
                Origin = "夸克网盘",
            };
            var request = new PlaybackStartRequest(
                media, source, 0, 0, playback.Url, playback.FileName, playback.HeaderFields,
                DirectLength: file.Size);

            await RunOnUiAsync(() => Shell.Navigate("player", request));
            var state = "no PlayerPage";
            for (var attempt = 0; attempt < 120; attempt++)
            {
                await Task.Delay(500);
                var snapshot = await SnapshotPlayerAsync();
                if (snapshot.Playing)
                {
                    state = $"playing pos={snapshot.Position:0.0}s duration={snapshot.Duration:0.0}s";
                    break;
                }

                if (snapshot.Error is not null)
                {
                    state = "error: " + snapshot.Error;
                    break;
                }
            }

            App.Log("QuarkPlayVerify " + state);
            if (state.StartsWith("playing", StringComparison.Ordinal))
            {
                await Task.Delay(3500);
                var later = await SnapshotPlayerAsync();
                App.Log($"QuarkPlayVerify later pos={later.Position:0.0}s duration={later.Duration:0.0}s");
            }
        }
        catch (Exception ex)
        {
            App.Log("QuarkPlayVerify FAILED " + ex);
        }
        finally
        {
            Environment.Exit(0);
        }
    }

    private static async Task<(bool Playing, double Position, double Duration, string? Error, string Status)> SnapshotPlayerAsync()
    {
        var playing = false;
        var position = 0.0;
        var duration = 0.0;
        string? error = null;
        var status = string.Empty;
        await RunOnUiAsync(() =>
        {
            if (Shell.RootFrameControl.Content is PlayerPage player)
            {
                playing = player.IsPlayingForSmoke;
                position = player.PositionForSmoke;
                duration = player.DurationForSmoke;
                error = player.ErrorForSmoke;
                status = player.StatusForSmoke;
            }
        });
        return (playing, position, duration, error, status);
    }

    /// <summary>
    /// Measures magnet time-to-first-frame through the real player path:
    /// TorrentStreamService -> RangeHttpServer -> mpv. Logs phase timings so
    /// startup regressions can be compared run to run.
    /// </summary>
    private static async Task RunTorrentPlayVerifyAsync(string magnet)
    {
        var started = System.Diagnostics.Stopwatch.GetTimestamp();
        double Elapsed() => System.Diagnostics.Stopwatch.GetElapsedTime(started).TotalSeconds;

        try
        {
            App.Log($"TorrentPlayVerify start elapsed={Elapsed():0.00}s");
            var hash = System.Text.RegularExpressions.Regex.Match(
                magnet, "urn:btih:([A-Za-z0-9]+)", System.Text.RegularExpressions.RegexOptions.IgnoreCase)
                .Groups[1].Value.ToLowerInvariant();
            var dnMatch = System.Text.RegularExpressions.Regex.Match(magnet, "[?&]dn=([^&]+)");
            var displayName = dnMatch.Success
                ? Uri.UnescapeDataString(dnMatch.Groups[1].Value).Replace('+', ' ').Trim()
                : hash;
            if (displayName.Length == 0)
            {
                displayName = hash;
            }

            var media = new MediaItem
            {
                Id = "verify-" + hash,
                Title = displayName,
                OriginalTitle = displayName,
                Kind = "movie",
            };
            App.Catalog.RegisterOnline(media);
            var source = new SourceCandidate
            {
                Id = "verify-" + hash,
                ProviderId = "magnet",
                ProviderName = "磁力",
                ProviderGlyph = "磁",
                ProviderColor = "#7DCCFF",
                FileName = displayName,
                Tags = ["磁力", "verify"],
                SizeText = "未知",
                Audio = "音轨由播放器读取",
                Subtitle = "可加载字幕",
                Score = 0,
                InfoHash = hash,
                MagnetUri = magnet,
                Origin = "verify",
            };
            var request = new PlaybackStartRequest(media, source, 0, 0);
            await RunOnUiAsync(() => Shell.Navigate("player", request));
            App.Log($"TorrentPlayVerify navigated elapsed={Elapsed():0.00}s");

            var lastStatus = string.Empty;
            for (var attempt = 0; attempt < 900; attempt++)
            {
                await Task.Delay(200);
                var snapshot = await SnapshotPlayerAsync();
                if (snapshot.Status != lastStatus)
                {
                    lastStatus = snapshot.Status;
                    App.Log($"TorrentPlayVerify status elapsed={Elapsed():0.00}s: {lastStatus}");
                }

                if (snapshot.Playing)
                {
                    App.Log($"TorrentPlayVerify FIRST FRAME elapsed={Elapsed():0.00}s duration={snapshot.Duration:0.0}s");
                    App.Log("TorrentPlayVerify delaying 6s");
                    await Task.Delay(6000);
                    App.Log("TorrentPlayVerify delay done, snapshot...");
                    var snapshotTask = SnapshotPlayerAsync();
                    var finished = await Task.WhenAny(snapshotTask, Task.Delay(5000));
                    if (finished != snapshotTask)
                    {
                        App.Log($"TorrentPlayVerify SNAPSHOT TIMEOUT elapsed={Elapsed():0.00}s (UI thread blocked)");
                        break;
                    }

                    var later = await snapshotTask;
                    App.Log($"TorrentPlayVerify later elapsed={Elapsed():0.00}s pos={later.Position:0.1}s");
                    break;
                }

                if (snapshot.Error is not null)
                {
                    App.Log($"TorrentPlayVerify error elapsed={Elapsed():0.00}s: {snapshot.Error}");
                    break;
                }
            }

            App.Log($"TorrentPlayVerify end elapsed={Elapsed():0.00}s");
        }
        catch (Exception ex)
        {
            App.Log($"TorrentPlayVerify FAILED elapsed={Elapsed():0.00}s {ex}");
        }
        finally
        {
            Environment.Exit(0);
        }
    }

    private static Task RunOnUiAsync(Action action)
    {
        var completion = new TaskCompletionSource<bool>();
        if (!Shell.DispatcherQueue.TryEnqueue(() =>
            {
                try
                {
                    action();
                    completion.TrySetResult(true);
                }
                catch (Exception ex)
                {
                    completion.TrySetException(ex);
                }
            }))
        {
            completion.TrySetException(new InvalidOperationException("UI dispatcher is unavailable."));
        }

        return completion.Task;
    }

    private static async Task RunSmokeAsync()
    {
        try
        {
            await SmokeRunner.RunAsync(Shell, SmokeOutput!);
            await ShutdownAsync();
            Environment.Exit(0);
        }
        catch (Exception ex)
        {
            Log("Smoke failed: " + ex);
            try
            {
                Directory.CreateDirectory(SmokeOutput!);
                File.WriteAllText(Path.Combine(SmokeOutput!, "smoke-error.txt"), ex.ToString());
            }
            catch
            {
                // already logged
            }

            await ShutdownAsync();
            Environment.Exit(1);
        }
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    public static void Log(string message)
    {
        DiagnosticsLog.Write(message);
    }
}
