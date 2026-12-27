using System.Text.Encodings.Web;
using System.Text.Json;
using CloudTv.Desktop.Models;
using CloudTv.Desktop.Pages;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Graphics.Imaging;
using Windows.Storage.Streams;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Drives the app end-to-end with the real online metadata, real free-magnet
/// source search and a real Sintel (CC-BY) torrent played through mpv.
/// Writes in-app screenshots plus a machine-readable report. Used only with --smoke.
/// </summary>
public static class SmokeRunner
{
    private sealed record Check(string Name, bool Pass, string Detail);

    public static async Task RunAsync(MainWindow window, string outputDirectory)
    {
        Directory.CreateDirectory(outputDirectory);
        var checks = new List<Check>();
        var screenshots = new List<string>();
        var startedAt = DateTimeOffset.Now;
        string? error = null;
        string? playerState = null;

        try
        {
            await Task.Delay(1100);
            var home = window.RootFrameControl.Content as HomePage;
            if (home is not null)
            {
                await WaitUntilAsync(
                    () => home.DiscoverMovieCountForSmoke > 0 && home.DiscoverSeriesCountForSmoke > 0,
                    25000, "发现页的 TMDB 实时片单");
                checks.Add(new Check(
                    "发现页加载 TMDB 实时片单",
                    home.DiscoverMovieCountForSmoke > 0 && home.DiscoverSeriesCountForSmoke > 0 &&
                    home.DiscoverMoviesForSmoke.All(item => item.IsOnline),
                    $"movies={home.DiscoverMovieCountForSmoke}, series={home.DiscoverSeriesCountForSmoke}"));
            }

            await ShotAsync(window, outputDirectory, "01-home.png", screenshots);
            if (home is not null)
            {
                home.ScrollForSmoke(540);
                await Task.Delay(650);
                await ShotAsync(window, outputDirectory, "02-home-catalogue.png", screenshots);
            }

            window.Navigate("favorites");
            await Task.Delay(550);
            await ShotAsync(window, outputDirectory, "03-empty-favorites.png", screenshots);
            window.Navigate("history");
            await Task.Delay(550);
            await ShotAsync(window, outputDirectory, "04-empty-history.png", screenshots);

            // ---------------------------------------------------- real search
            window.Navigate("search");
            await Task.Delay(500);
            var search = window.RootFrameControl.Content as SearchPage
                         ?? throw new InvalidOperationException("SearchPage was not the frame content.");
            await WaitUntilAsync(() => !search.IsOnlineLoadingForSmoke, 25000, "TMDB 实时片库");
            checks.Add(new Check(
                "搜索页空查询加载 TMDB 实时片库",
                search.OnlineResultCountForSmoke > 0 && search.OnlineItemsForSmoke.All(item => item.IsOnline),
                $"items={search.OnlineResultCountForSmoke}"));

            search.SetQueryForSmoke("沙丘");
            await Task.Delay(450);
            await WaitUntilAsync(() => !search.IsOnlineLoadingForSmoke, 15000, "在线搜索「沙丘」");
            checks.Add(new Check(
                "搜索「沙丘」结果来自 TMDB 在线片库",
                search.OnlineResultCountForSmoke > 0 &&
                search.OnlineItemsForSmoke.All(item => item.IsOnline),
                $"online={search.OnlineResultCountForSmoke}"));
            await Task.Delay(1400); // let the remote poster images finish loading
            await ShotAsync(window, outputDirectory, "05-search-dune.png", screenshots);

            search.SetQueryForSmoke("教父");
            await Task.Delay(500);
            await WaitUntilAsync(() => !search.IsOnlineLoadingForSmoke, 15000, "在线搜索「教父」");
            var godfather = search.OnlineItemsForSmoke.FirstOrDefault(item => item.ImdbId == "tt0068646")
                            ?? search.OnlineItemsForSmoke.FirstOrDefault(item => !string.IsNullOrWhiteSpace(item.ImdbId));
            checks.Add(new Check(
                "在线搜索「教父」找到有 IMDb 编号的条目",
                godfather is not null,
                godfather is null ? "no result" : $"{godfather.Id} · {godfather.Title}"));
            await Task.Delay(1400); // remote posters
            await ShotAsync(window, outputDirectory, "06-search-online.png", screenshots);

            window.Navigate("search", new SearchRequest(Kind: "movie", Genre: "科幻"));
            await Task.Delay(450);
            var filterSearch = window.RootFrameControl.Content as SearchPage
                               ?? throw new InvalidOperationException("SearchPage was not the frame content.");
            await WaitUntilAsync(() => !filterSearch.IsOnlineLoadingForSmoke, 15000, "在线搜索「科幻」");
            checks.Add(new Check(
                "TMDB 电影 + 科幻题材筛选",
                filterSearch.OnlineResultCountForSmoke > 0 &&
                filterSearch.OnlineItemsForSmoke.All(item =>
                    item.Kind == "movie" &&
                    item.Genres.Any(genre => genre is "科幻" or "Sci-Fi & Fantasy")),
                $"count={filterSearch.OnlineResultCountForSmoke}, items=[{string.Join(",", filterSearch.OnlineItemsForSmoke.Take(3).Select(item => item.Title))}]"));
            await ShotAsync(window, outputDirectory, "07-search-filter.png", screenshots);

            filterSearch.SetQueryForSmoke("不存在的片名xyz");
            await Task.Delay(500);
            await WaitUntilAsync(() => !filterSearch.IsOnlineLoadingForSmoke, 15000, "在线搜索空结果");
            await Task.Delay(250);
            checks.Add(new Check(
                "搜索空结果显示空状态",
                filterSearch.OnlineResultCountForSmoke == 0,
                $"online={filterSearch.OnlineResultCountForSmoke}"));
            await ShotAsync(window, outputDirectory, "08-search-empty.png", screenshots);

            // ------------------------------------------- online metadata detail
            if (godfather is not null)
            {
                window.Navigate("detail", godfather.Id);
                var onlineDetail = await WaitForDetailAsync(window, 45000, "在线详情（教父）");
                checks.Add(new Check(
                    "在线详情加载中文元数据",
                    onlineDetail.MediaIdForSmoke == godfather.Id &&
                    !string.IsNullOrWhiteSpace(onlineDetail.TitleForSmoke),
                    onlineDetail.TitleForSmoke ?? "no title"));
                await ShotAsync(window, outputDirectory, "09-online-detail.png", screenshots);
                await WaitUntilAsync(() => !onlineDetail.SourceLoadingForSmoke, 45000, "在线详情片源搜索");
                checks.Add(new Check(
                    "在线条目（教父）的真实免费磁力搜索有结果",
                    onlineDetail.SourceCountForSmoke > 0,
                    $"sources={onlineDetail.SourceCountForSmoke}, error={onlineDetail.SourceErrorForSmoke ?? "none"}"));
                onlineDetail.ScrollToSourcesForSmoke();
                await Task.Delay(700);
                await ShotAsync(window, outputDirectory, "10-online-detail-sources.png", screenshots);
            }

            // ---------------------------------------------- curated detail etc.
            window.Navigate("detail", "interstellar");
            var detail = await WaitForDetailAsync(window, 45000, "《星际穿越》片源搜索");
            checks.Add(new Check(
                "《星际穿越》真实免费磁力搜索有结果",
                detail.SourceCountForSmoke > 0 && detail.SourceErrorForSmoke is null,
                $"sources={detail.SourceCountForSmoke}, error={detail.SourceErrorForSmoke ?? "none"}"));
            await ShotAsync(window, outputDirectory, "11-detail-top.png", screenshots);

            detail.ScrollToSourcesForSmoke();
            await Task.Delay(700);
            await ShotAsync(window, outputDirectory, "12-detail-sources.png", screenshots);

            var seedersSorted = detail.SourcesForSmoke
                .Zip(detail.SourcesForSmoke.Skip(1), (a, b) => (a.Seeders ?? -1) >= (b.Seeders ?? -1))
                .All(ok => ok);
            checks.Add(new Check(
                "片源默认按做种数从高到低排序",
                detail.SourceCountForSmoke > 1 && seedersSorted,
                $"top={detail.SourcesForSmoke[0].Seeders} · {detail.SourcesForSmoke[0].FileName}"));

            detail.ToggleFavoriteForSmoke();
            await Task.Delay(400);
            checks.Add(new Check(
                "收藏《星际穿越》并持久化",
                App.Store.IsFavorite("interstellar") && App.Store.State.Favorites.Count == 1,
                $"favorites=[{string.Join(",", App.Store.State.Favorites)}]"));
            await ShotAsync(window, outputDirectory, "13-detail-favorited.png", screenshots);
            await Task.Delay(2700);

            detail.SortByQualityForSmoke();
            await Task.Delay(500);
            var qualitySorted = detail.SourcesForSmoke
                .Zip(detail.SourcesForSmoke.Skip(1), (a, b) => a.Score >= b.Score)
                .All(ok => ok);
            checks.Add(new Check(
                "片源可切换为「画质优先」",
                detail.SourceCountForSmoke > 1 && qualitySorted,
                $"topScore={detail.SourcesForSmoke[0].Score}"));
            await ShotAsync(window, outputDirectory, "14-detail-quality-sort.png", screenshots);
            detail.SortBySeedersForSmoke();
            await Task.Delay(300);

            await detail.LoadCloudSharesForSmokeAsync();
            var cloudShareCount = detail.CloudShareCountForSmoke;
            var cloudShareProviders = detail.CloudShareProvidersForSmoke;
            checks.Add(new Check(
                "PanSou 网盘分享搜索返回公开分享链接",
                cloudShareCount > 0 &&
                cloudShareProviders.All(provider => provider is "quark" or "baidu"),
                $"count={cloudShareCount}, providers=[{string.Join(",", cloudShareProviders)}]"));
            detail.ScrollToBottomForSmoke();
            await Task.Delay(600);
            detail.ScrollToBottomForSmoke();
            await Task.Delay(500);
            await ShotAsync(window, outputDirectory, "14b-cloud-shares.png", screenshots);

            var cloudFileCount = await detail.LoadFirstCloudShareFilesForSmokeAsync();
            checks.Add(new Check(
                "夸克网盘分享可匿名解析出真实视频文件",
                cloudFileCount > 0,
                $"files={cloudFileCount}"));
            detail.ScrollToBottomForSmoke();
            await Task.Delay(600);
            detail.ScrollToBottomForSmoke();
            await Task.Delay(500);
            await ShotAsync(window, outputDirectory, "14c-cloud-files.png", screenshots);

            // -------------------------------------------------- real series
            window.Navigate("detail", "severance");
            var series = await WaitForDetailAsync(window, 45000, "《人生切割术》S01E01 片源");
            checks.Add(new Check(
                "剧集 S01E01 真实免费磁力搜索有结果",
                series.SourceCountForSmoke > 0,
                $"sources={series.SourceCountForSmoke}, error={series.SourceErrorForSmoke ?? "none"}"));
            await ShotAsync(window, outputDirectory, "15-series-detail.png", screenshots);

            // --------------------------- real playback: Sintel (CC-BY, IMDb tt1727587)
            var sintelList = await App.Online.SearchAsync("Sintel", "movie");
            var sintel = sintelList.FirstOrDefault(item => item.ImdbId == "tt1727587");
            checks.Add(new Check("在线搜索找到开放影片 Sintel（tt1727587）", sintel is not null,
                sintel is null ? "no result" : $"{sintel.Id} · {sintel.Title}"));

            if (sintel is not null)
            {
                window.Navigate("detail", sintel.Id);
                var sintelDetail = await WaitForDetailAsync(window, 45000, "Sintel 片源");
                var candidates = sintelDetail.SourcesForSmoke;
                checks.Add(new Check(
                    "Sintel 真实免费磁力搜索有结果",
                    candidates.Count > 0,
                    $"sources={candidates.Count}, error={sintelDetail.SourceErrorForSmoke ?? "none"}"));

                var chosen = candidates
                    .Where(candidate => candidate.FileName.Contains("1080p", StringComparison.OrdinalIgnoreCase))
                    .OrderByDescending(candidate => candidate.Seeders ?? -1)
                    .FirstOrDefault()
                    ?? candidates.OrderByDescending(candidate => candidate.Seeders ?? -1).FirstOrDefault();

                if (chosen is not null)
                {
                    playerState = "starting";
                    PlayerPage? player = null;
                    var attempts = candidates
                        .OrderByDescending(candidate => candidate.Seeders ?? -1)
                        .ThenByDescending(candidate => candidate.Score)
                        .Take(3)
                        .ToList();
                    var attemptNumber = 0;
                    foreach (var candidate in attempts)
                    {
                        attemptNumber++;
                        playerState = "starting (attempt " + attemptNumber + ")";
                        sintelDetail.PlaySourceForSmoke(candidate.Id);
                        var deadline = DateTime.UtcNow.AddSeconds(150);
                        while (DateTime.UtcNow < deadline)
                        {
                            await Task.Delay(500);
                            player = window.RootFrameControl.Content as PlayerPage;
                            if (player is null)
                            {
                                continue;
                            }

                            if (player.IsPlayingForSmoke || player.ErrorForSmoke is not null)
                            {
                                break;
                            }
                        }

                        playerState = player?.IsPlayingForSmoke == true
                            ? $"playing pos={player.PositionForSmoke:0.0}s duration={player.DurationForSmoke:0.0}s"
                            : "error: " + (player?.ErrorForSmoke ?? player?.StatusForSmoke ?? "no PlayerPage");
                        if (player?.IsPlayingForSmoke == true)
                        {
                            break;
                        }
                    }

                    checks.Add(new Check(
                        "Sintel 真实磁力片源通过 mpv 播出首帧",
                        player?.IsPlayingForSmoke == true,
                        $"{playerState} · attempts={attemptNumber}"));

                    if (player?.IsPlayingForSmoke == true)
                    {
                        var autoSubtitleLoaded = false;
                        for (var attempt = 0; attempt < 60; attempt++)
                        {
                            if (player.AutoSubtitleLoadedForSmoke)
                            {
                                autoSubtitleLoaded = true;
                                break;
                            }

                            await Task.Delay(500);
                        }

                        checks.Add(new Check(
                            "自动匹配中文字幕已加载",
                            autoSubtitleLoaded,
                            $"autoLoaded={autoSubtitleLoaded}"));
                        var subtitlePath = Path.Combine(outputDirectory, "sintel-smoke.srt");
                        await File.WriteAllTextAsync(
                            subtitlePath,
                            "1\n00:00:00,000 --> 00:00:45,000\nCloudTV · 外挂字幕已加载\n");
                        var subtitleAdded = await player.AddExternalSubtitleForSmokeAsync(subtitlePath);
                        await Task.Delay(400);
                        var subtitleState = await player.SubtitleStateForSmokeAsync();
                        checks.Add(new Check(
                            "外挂字幕已加载并选中",
                            subtitleAdded && subtitleState.SubtitleSelected && subtitleState.SubtitleTracks > 0,
                            $"tracks={subtitleState.SubtitleTracks}, selected={subtitleState.SubtitleSelected}, added={subtitleAdded}"));
                        var audioTracks = await player.AudioTrackCountForSmokeAsync();
                        checks.Add(new Check(
                            "音轨列表可读取",
                            audioTracks >= 1,
                            $"audioTracks={audioTracks}"));

                        // The film fades in from black for the first few seconds.
                        // Wait until a real snowy frame is visible for the live shot.
                        await Task.Delay(5200);
                        await ShotAsync(window, outputDirectory, "16-player.png", screenshots);
                        // run-smoke.ps1 captures the live mpv window in this window.
                        await Task.Delay(2600);
                        var delayOk = await player.SetSubtitleDelayForSmokeAsync(0.3);
                        var delayedState = await player.SubtitleStateForSmokeAsync();
                        checks.Add(new Check(
                            "字幕延迟可调（+0.3 秒）",
                            delayOk,
                            $"sub-delay={delayedState.Delay:0.0}s"));
                        await player.SetSubtitleDelayForSmokeAsync(0);
                        var onlineSubtitles = await player.SearchOnlineSubtitlesForSmokeAsync();
                        checks.Add(new Check(
                            "OpenSubtitles 在线字幕搜索有结果",
                            onlineSubtitles.Total > 0 && onlineSubtitles.Chinese > 0,
                            $"total={onlineSubtitles.Total}, chinese={onlineSubtitles.Chinese}"));
                        var onlineApplied = await player.ApplyFirstOnlineSubtitleForSmokeAsync();
                        checks.Add(new Check(
                            "在线字幕可下载并加载到 mpv",
                            onlineApplied,
                            $"applied={onlineApplied}"));
                        var fpsAlignmentOk = await player.TestSubtitleFpsAlignmentForSmokeAsync();
                        checks.Add(new Check(
                            "字幕 FPS 失配可自动缩放",
                            fpsAlignmentOk,
                            $"applied={fpsAlignmentOk}"));
                        var speedOk = await player.SetSpeedForSmokeAsync(1.5);
                        checks.Add(new Check(
                            "播放速度可调（1.5×）",
                            speedOk,
                            $"speed={await player.GetSpeedForSmokeAsync():0.00}"));
                        await player.SetSpeedForSmokeAsync(1);
                        var volumeOk = await player.SetVolumeForSmokeAsync(35);
                        checks.Add(new Check(
                            "音量可调（35%）",
                            volumeOk,
                            $"volume={await player.GetVolumeForSmokeAsync():0}"));
                        await player.SetVolumeForSmokeAsync(80);
                        checks.Add(new Check(
                            "mpv 返回有效时长与播放进度",
                            player.DurationForSmoke > 0 && player.PositionForSmoke > 0.05,
                            $"position={player.PositionForSmoke:0.0}s duration={player.DurationForSmoke:0.0}s"));
                        checks.Add(new Check(
                            "真实播放写入历史记录",
                            App.Store.State.History.Any(record => record.MediaId == sintel.Id),
                            $"history={App.Store.State.History.Count}"));
                        var progressRecord = App.Store.State.History.FirstOrDefault(record => record.MediaId == sintel.Id);
                        checks.Add(new Check(
                            "播放进度写入历史记录",
                            progressRecord is not null && progressRecord.PositionSeconds > 0.5 && progressRecord.DurationSeconds > 0,
                            $"position={progressRecord?.PositionSeconds:0.0}s duration={progressRecord?.DurationSeconds:0.0}s"));
                        var widthBeforeFullScreen = player.VideoHostWidthForSmoke;
                        var fullScreenEntered = player.ToggleFullScreenForSmoke();
                        await Task.Delay(350);
                        checks.Add(new Check(
                            "播放器可进入全屏",
                            fullScreenEntered && player.IsFullScreenForSmoke && player.FullScreenLayoutForSmoke &&
                            window.PlayerChromeHiddenForSmoke && player.VideoHostWidthForSmoke > widthBeforeFullScreen + 100,
                            $"fullScreen={fullScreenEntered && player.IsFullScreenForSmoke}, layout={player.FullScreenLayoutForSmoke}, chromeHidden={window.PlayerChromeHiddenForSmoke}, videoWidth={widthBeforeFullScreen:0}->{player.VideoHostWidthForSmoke:0}"));
                        player.ToggleFullScreenForSmoke();
                        await Task.Delay(350);
                        checks.Add(new Check(
                            "退出全屏恢复界面",
                            !player.IsFullScreenForSmoke && !window.PlayerChromeHiddenForSmoke &&
                            player.VideoHostWidthForSmoke <= widthBeforeFullScreen + 1,
                            $"fullScreen={player.IsFullScreenForSmoke}, chromeHidden={window.PlayerChromeHiddenForSmoke}, videoWidth={player.VideoHostWidthForSmoke:0}"));
                    }
                }
            }

            window.Navigate("favorites");
            await Task.Delay(700);
            await ShotAsync(window, outputDirectory, "17-favorites.png", screenshots);

            window.Navigate("history");
            await Task.Delay(800);
            await ShotAsync(window, outputDirectory, "18-history.png", screenshots);

            window.Navigate("settings");
            await Task.Delay(650);
            await ShotAsync(window, outputDirectory, "19-settings.png", screenshots);

            if (window.RootFrameControl.Content is SettingsPage settings)
            {
                var cacheBytesBefore = settings.CacheBytesForSmoke;
                var cacheCleared = settings.ClearCacheForSmoke();
                checks.Add(new Check(
                    "缓存清理可用",
                    cacheCleared,
                    $"before={cacheBytesBefore}, after={settings.CacheBytesForSmoke}"));
                var hardwareBefore = settings.HardwareDecodingForSmoke;
                settings.ToggleHardwareForSmoke();
                await Task.Delay(350);
                var hardwareAfter = settings.HardwareDecodingForSmoke;
                checks.Add(new Check(
                    "设置开关写入本机偏好",
                    hardwareBefore && !hardwareAfter,
                    $"HardwareDecoding {hardwareBefore} -> {hardwareAfter}"));
                settings.ToggleHardwareForSmoke();
                await Task.Delay(250);
                settings.ScrollForSmoke(520);
                await Task.Delay(650);
                await ShotAsync(window, outputDirectory, "20-settings-more.png", screenshots);

                settings.ToggleKnabenForSmoke();
                settings.ToggleQuarkShareForSmoke();
                await Task.Delay(300);
                var knabenOff = !settings.KnabenEnabledForSmoke;
                var quarkShareOff = !settings.QuarkShareEnabledForSmoke;
                window.Navigate("detail", "interstellar");
                var noKnabenDetail = await WaitForDetailAsync(window, 45000, "关闭 Knaben 后的《星际穿越》片源");
                var origins = noKnabenDetail.SourcesForSmoke.Select(source => source.Origin).ToList();
                checks.Add(new Check(
                    "关闭 Knaben 后不再查询该来源",
                    knabenOff && noKnabenDetail.SourceCountForSmoke > 0 &&
                    origins.All(origin => !origin.Contains("Knaben", StringComparison.OrdinalIgnoreCase)),
                    $"sources={noKnabenDetail.SourceCountForSmoke}, origins=[{string.Join(",", origins.Distinct())}]"));

                var oppenheimer = App.Catalog.Find("oppenheimer");
                if (oppenheimer is not null)
                {
                    var filteredShares = await PanSouShareService.SearchAsync(
                        oppenheimer, App.Store.State.Settings, App.StorageRoot);
                    checks.Add(new Check(
                        "关闭夸克网盘分享后不再返回夸克链接",
                        quarkShareOff && filteredShares.All(share => share.Provider != "quark"),
                        $"count={filteredShares.Count}, providers=[{string.Join(",", filteredShares.Select(share => share.Provider).Distinct())}]"));

                }

                App.Store.State.Settings.EnableKnaben = true;
                App.Store.State.Settings.SearchQuarkShares = true;
                App.Store.Save();
            }

            window.Navigate("home");
            await Task.Delay(700);
            if (window.RootFrameControl.Content is HomePage personalizedHome)
            {
                personalizedHome.ScrollForSmoke(380);
                await Task.Delay(650);
                await ShotAsync(window, outputDirectory, "21-home-personalized.png", screenshots);
            }
        }
        catch (Exception ex)
        {
            error = ex.ToString();
            App.Log("Smoke flow exception: " + ex);
        }

        var report = new
        {
            app = "CloudTV for Windows 0.7.0",
            startedAt = startedAt.ToString("O"),
            completedAt = DateTimeOffset.Now.ToString("O"),
            catalog = new
            {
                items = App.Catalog.Items.Count,
                movies = App.Catalog.Movies.Count,
                series = App.Catalog.Series.Count,
                featured = App.Catalog.Featured.Count,
            },
            checks,
            screenshots,
            player = playerState,
            error,
            favorites = App.Store.State.Favorites,
            history = App.Store.State.History.Select(record => new
            {
                record.MediaId,
                record.SourceId,
                record.SourceLabel,
                record.ProviderName,
                record.SizeText,
                record.Season,
                record.Episode,
                watchedAt = record.WatchedAt.ToString("O"),
            }),
            passed = error is null && checks.Count > 0 && checks.All(check => check.Pass),
        };

        var options = new JsonSerializerOptions
        {
            WriteIndented = true,
            Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        };
        await File.WriteAllTextAsync(
            Path.Combine(outputDirectory, "smoke-report.json"),
            JsonSerializer.Serialize(report, options));

        if (error is not null)
        {
            throw new InvalidOperationException("Smoke flow failed: " + error.Split('\n')[0]);
        }
    }

    private static async Task<DetailPage> WaitForDetailAsync(MainWindow window, int timeoutMs, string label)
    {
        var deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
        while (DateTime.UtcNow < deadline)
        {
            await Task.Delay(200);
            if (window.RootFrameControl.Content is DetailPage page &&
                page.MediaIdForSmoke is not null &&
                !page.SourceLoadingForSmoke)
            {
                return page;
            }
        }

        throw new TimeoutException("等待详情页超时：" + label);
    }

    private static async Task WaitUntilAsync(Func<bool> condition, int timeoutMs, string label)
    {
        var deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
        while (!condition())
        {
            if (DateTime.UtcNow >= deadline)
            {
                throw new TimeoutException("等待超时：" + label);
            }

            await Task.Delay(150);
        }
    }

    private static async Task ShotAsync(
        MainWindow window,
        string outputDirectory,
        string fileName,
        List<string> screenshots)
    {
        await CaptureAsync(window, Path.Combine(outputDirectory, fileName));
        screenshots.Add(fileName);
    }

    public static async Task CaptureAsync(Window window, string path)
    {
        if (window.Content is not FrameworkElement root)
        {
            throw new InvalidOperationException("Window content is not a FrameworkElement.");
        }

        var bitmap = new RenderTargetBitmap();
        await bitmap.RenderAsync(root);
        var width = bitmap.PixelWidth;
        var height = bitmap.PixelHeight;
        if (width == 0 || height == 0)
        {
            throw new InvalidOperationException("RenderTargetBitmap returned an empty image.");
        }

        var pixels = await bitmap.GetPixelsAsync();
        var pixelBytes = new byte[pixels.Length];
        using (var pixelReader = DataReader.FromBuffer(pixels))
        {
            pixelReader.ReadBytes(pixelBytes);
        }

        using var stream = new InMemoryRandomAccessStream();
        var encoder = await BitmapEncoder.CreateAsync(BitmapEncoder.PngEncoderId, stream);
        encoder.SetPixelData(
            BitmapPixelFormat.Bgra8,
            BitmapAlphaMode.Premultiplied,
            (uint)width,
            (uint)height,
            96,
            96,
            pixelBytes);
        await encoder.FlushAsync();

        var png = new byte[(int)stream.Size];
        using (var pngReader = new DataReader(stream.GetInputStreamAt(0)))
        {
            await pngReader.LoadAsync((uint)stream.Size);
            pngReader.ReadBytes(png);
        }

        await File.WriteAllBytesAsync(path, png);
        App.Log($"Captured {Path.GetFileName(path)} {width}x{height} ({png.Length} bytes)");
    }
}
