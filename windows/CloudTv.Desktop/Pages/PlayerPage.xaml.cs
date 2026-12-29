using CloudTv.Desktop.Models;
using CloudTv.Desktop.Services;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Navigation;
using Windows.Foundation;
using Windows.Storage.Pickers;

namespace CloudTv.Desktop.Pages;

public sealed partial class PlayerPage : Page
{
    private const string PlayGlyph = "\uE768";
    private const string PauseGlyph = "\uE769";

    private PlaybackStartRequest? _request;
    private PlaybackSession? _session;
    private DispatcherQueueTimer? _timer;
    private DispatcherQueueTimer? _seekTimer;
    private int _pollInFlight;
    private int _generation;
    private bool _updatingSlider;
    private bool _draggingSlider;
    private bool _hasFirstFrame;
    private double _pendingSeek;
    private string? _lastError;
    private bool _settingTrackCombos;
    private bool _autoSubtitleTried;
    private bool _autoSubtitleLoaded;
    private DateTime _lastProgressSavedAt = DateTime.MinValue;
    private bool _isFullScreen;
    private bool _fullScreenChromeVisible;
    private DispatcherQueueTimer? _fullScreenChromeTimer;
    private Thickness _normalRootMargin;
    private int _subtitleChoice;
    private bool _manualSubtitle;
    private CancellationTokenSource? _alignCts;
    private double _subtitleDelay;
    private IReadOnlyList<OnlineSubtitle> _onlineSubtitles = [];

    private MpvPlaybackSession? CurrentMpv => _session?.Player;

    public PlayerPage()
    {
        InitializeComponent();
        _normalRootMargin = PlayerRoot.Margin;
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);
        if (e.Parameter is not PlaybackStartRequest request)
        {
            App.Shell.GoBack("home");
            return;
        }

        _request = request;
        BindRequest(request);
        await RunPlaybackAsync(request);
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        base.OnNavigatedFrom(e);
        SaveLastPosition();
        _generation++;
        _subtitleChoice++;
        _alignCts?.Cancel();
        _alignCts?.Dispose();
        _alignCts = null;
        _timer?.Stop();
        _seekTimer?.Stop();

        var session = _session;
        _session = null;
        if (session is not null)
        {
            _ = App.Playback.EndAsync(session);
        }

        SetFullScreen(false);
    }

    private void BindRequest(PlaybackStartRequest request)
    {
        var source = request.Source;
        var media = request.Media;
        TitleText.Text = media.Title;
        SubtitleText.Text = media.IsSeries
            ? $"{media.OriginalTitle}  ·  {media.MetaLine}  ·  S{request.Season:00}E{request.Episode:00}"
            : $"{media.OriginalTitle}  ·  {media.MetaLine}";
        ProviderBadge.Background = source.ProviderBrush;
        ProviderGlyphText.Text = source.ProviderGlyph;
        SourceNameText.Text = $"{source.ProviderName} · {source.Origin}";
        SourceMetricText.Text = source.MetricText;
        SourceSizeText.Text = source.SizeText;
        FileNameText.Text = source.FileName;
    }

    private async Task RunPlaybackAsync(PlaybackStartRequest request)
    {
        SaveLastPosition();
        _alignCts?.Cancel();
        var generation = ++_generation;
        _timer?.Stop();
        _seekTimer?.Stop();
        _hasFirstFrame = false;
        _autoSubtitleTried = false;
        _autoSubtitleLoaded = false;
        _lastProgressSavedAt = DateTime.MinValue;
        _subtitleDelay = 0;
        _subtitleChoice++;
        _manualSubtitle = false;
        _onlineSubtitles = [];
        OnlineSubtitleCombo.Items.Clear();
        OnlineSubtitleCombo.Visibility = Visibility.Collapsed;
        LoadOnlineSubtitleButton.Visibility = Visibility.Collapsed;
        OnlineSubtitleStatusText.Visibility = Visibility.Collapsed;
        SubtitleAlignmentStatusText.Visibility = Visibility.Collapsed;

        _updatingSlider = true;
        try
        {
            SeekSlider.Maximum = 1;
            SeekSlider.Value = 0;
        }
        finally
        {
            _updatingSlider = false;
        }

        TimeText.Text = "0:00 / 0:00";
        PlayPauseIcon.Glyph = PlayGlyph;
        PlayPauseButton.IsEnabled = false;
        SeekSlider.IsEnabled = false;
        RetryButton.Visibility = Visibility.Collapsed;
        _lastError = null;
        LoadingRing.IsActive = true;
        LoadingTitle.Text = "正在准备片源…";
        LoadingDetail.Text = request.CloudUrl is null ? "正在向节点获取种子元数据，请稍候。" : "正在连接夸克网盘…";
        LoadingLayer.Visibility = Visibility.Visible;
        StatusText.Text = request.CloudUrl is null ? "正在搜索并连接 P2P 节点…" : "正在准备网盘播放…";
        TracksStatusText.Text = string.Empty;
        SubtitleDelayText.Text = "字幕延迟：0.0 秒";
        _settingTrackCombos = true;
        try
        {
            SubtitleCombo.Items.Clear();
            AudioCombo.Items.Clear();
            var saved = App.Store.State.Settings;
            SpeedCombo.SelectedIndex = FindSpeedIndex(saved.PlaybackSpeed);
            VolumeSlider.Value = Math.Clamp(saved.PlaybackVolume, 0, 100);
        }
        finally
        {
            _settingTrackCombos = false;
        }

        var settings = App.Store.State.Settings;
        var session = new PlaybackSession(
            request,
            App.StorageRoot,
            WinRT.Interop.WindowNative.GetWindowHandle(App.Shell),
            WaitForPlaybackSurfaceAsync,
            new PlaybackOptions(
                settings.HardwareDecoding,
                settings.AutoPlay,
                settings.PlaybackSpeed,
                settings.PlaybackVolume,
                ResolveResumeSeconds(FindPreviousHistory(request))));
        _session = session;

        var progress = new Progress<TorrentStatus>(status =>
        {
            if (generation == _generation)
            {
                ApplyTorrentStatus(status);
            }
        });
        var stages = new Progress<PlaybackStageUpdate>(update =>
        {
            if (generation == _generation)
            {
                ApplyPlaybackStage(update);
            }
        });

        try
        {
            await App.Playback.BeginAsync(session);
            if (generation != _generation || !ReferenceEquals(_session, session))
            {
                await App.Playback.EndAsync(session);
                return;
            }

            await session.StartAsync(progress, stages);
            if (generation != _generation || !ReferenceEquals(_session, session))
            {
                return;
            }

            StartTimer(generation, session.CancellationToken);
        }
        catch (OperationCanceledException)
        {
            // Navigating away, stopping the page or starting another source.
        }
        catch (Exception ex)
        {
            if (generation == _generation && ReferenceEquals(_session, session))
            {
                App.Log($"Player start failed: {ex.GetType().Name}");
                _session = null;
                await App.Playback.EndAsync(session);
                ShowPlaybackError(ex.Message);
            }
        }
    }

    private void ApplyPlaybackStage(PlaybackStageUpdate update)
    {
        if (update.FileName is not null)
        {
            FileNameText.Text = update.FileName;
        }

        if (update.LoadingTitle is not null)
        {
            LoadingTitle.Text = update.LoadingTitle;
        }

        if (update.LoadingDetail is not null)
        {
            LoadingDetail.Text = update.LoadingDetail;
        }

        if (update.StatusText is not null)
        {
            StatusText.Text = update.StatusText;
        }
    }

    private async Task<PlaybackSurfaceBounds?> WaitForPlaybackSurfaceAsync(CancellationToken token)
    {
        if (!await WaitForVideoBoundsAsync(token))
        {
            return null;
        }

        return TryGetVideoBounds(out var x, out var y, out var width, out var height)
            ? new PlaybackSurfaceBounds(x, y, width, height)
            : null;
    }

    private static HistoryRecord? FindPreviousHistory(PlaybackStartRequest request) =>
        App.Store.State.History.FirstOrDefault(record =>
            record.MediaId.Equals(request.Media.Id, StringComparison.OrdinalIgnoreCase) &&
            record.Season == request.Season && record.Episode == request.Episode);

    private static double ResolveResumeSeconds(HistoryRecord? previous)
    {
        if (previous is null || previous.PositionSeconds < 15)
        {
            return 0;
        }

        if (previous.DurationSeconds > 0 && previous.PositionSeconds > previous.DurationSeconds - 15)
        {
            return 0;
        }

        return previous.PositionSeconds;
    }

    private void SaveLastPosition()
    {
        if (_hasFirstFrame && CurrentMpv is { Position: > 0, Duration: > 0 } mpv && _request is { } request)
        {
            App.Store.UpdatePlaybackProgress(request.Media.Id, request.Season, request.Episode, mpv.Position, mpv.Duration);
        }
    }

    private int BeginSubtitleChoice()
    {
        _manualSubtitle = true;
        _alignCts?.Cancel();
        SubtitleAlignmentStatusText.Visibility = Visibility.Collapsed;
        return ++_subtitleChoice;
    }

    private void ApplyTorrentStatus(TorrentStatus status)
    {
        if (_hasFirstFrame)
        {
            return;
        }

        LoadingTitle.Text = status.Stage switch
        {
            "metadata" => "正在获取种子元数据…",
            "file" => "正在准备视频文件…",
            "ready" => "正在启动播放器…",
            _ => "正在准备片源…",
        };
        LoadingDetail.Text = $"{status.Message}\n已连接 {status.Connections} 个节点 · 下载 {FormatRate(status.BytesPerSecond)} · 缓存 {status.Percent:0.0}%";
    }

    private void StartTimer(int generation, CancellationToken token)
    {
        _timer?.Stop();
        _timer = DispatcherQueue.CreateTimer();
        _timer.Interval = TimeSpan.FromMilliseconds(500);
        _timer.IsRepeating = true;
        _timer.Tick += async (_, _) =>
        {
            if (generation != _generation || Interlocked.Exchange(ref _pollInFlight, 1) != 0)
            {
                return;
            }

            try
            {
                await PollPlaybackAsync(generation, token);
            }
            finally
            {
                Interlocked.Exchange(ref _pollInFlight, 0);
            }
        };
        _timer.Start();
    }

    private async Task PollPlaybackAsync(int generation, CancellationToken token)
    {
        if (generation != _generation)
        {
            return;
        }

        var session = _session;
        var mpv = session?.Player;
        if (session is null || mpv is null)
        {
            return;
        }

        try
        {
            await mpv.RefreshAsync(token);
        }
        catch (OperationCanceledException)
        {
            return;
        }
        catch (Exception ex)
        {
            App.Log("Playback poll failed: " + ex.GetType().Name);
            return;
        }

        if (generation != _generation || !ReferenceEquals(session, _session) ||
            !ReferenceEquals(mpv, session.Player))
        {
            return;
        }

        if (mpv.HasExited && !mpv.Ended)
        {
            _timer?.Stop();
            if (ReferenceEquals(_session, session))
            {
                _session = null;
            }

            await App.Playback.EndAsync(session);
            if (generation == _generation)
            {
                ShowPlaybackError(_hasFirstFrame
                    ? "播放器意外退出。片源可能无法解码，或网络连接已经中断。"
                    : "mpv 已退出，还没有开始播放。这个片源可能无法解码，或连接已经中断。");
            }

            return;
        }

        var duration = mpv.Duration;
        var position = mpv.Position;

        if (!_draggingSlider)
        {
            _updatingSlider = true;
            try
            {
                SeekSlider.Maximum = Math.Max(1, duration);
                SeekSlider.Value = Math.Clamp(position, 0, Math.Max(1, duration));
            }
            finally
            {
                _updatingSlider = false;
            }
        }

        TimeText.Text = $"{FormatTime(position)} / {FormatTime(duration)}";
        PlayPauseIcon.Glyph = mpv.IsPaused || mpv.Ended ? PlayGlyph : PauseGlyph;

        if (position > 0.05 || duration > 0)
        {
            MarkPlaying();
        }

        if (_request is { } historyRequest &&
            duration > 0 && position > 0 &&
            DateTime.UtcNow - _lastProgressSavedAt >= TimeSpan.FromSeconds(4))
        {
            _lastProgressSavedAt = DateTime.UtcNow;
            App.Store.UpdatePlaybackProgress(
                historyRequest.Media.Id, historyRequest.Season, historyRequest.Episode, position, duration);
        }

        var snapshot = session.Torrent?.Snapshot();
        if (snapshot is not null)
        {
            StatusText.Text = mpv.Ended
                ? "播放结束 · 点击播放可从开头重播。"
                : $"P2P 边下边播 · {snapshot.Connections} 个连接 · {FormatRate(snapshot.BytesPerSecond)} · 缓存 {snapshot.Percent:0.0}%";
            if (!_hasFirstFrame)
            {
                LoadingDetail.Text = $"{snapshot.Message}\n已连接 {snapshot.Connections} 个节点 · 下载 {FormatRate(snapshot.BytesPerSecond)} · 缓存 {snapshot.Percent:0.0}%";
            }
        }
    }

    private void MarkPlaying()
    {
        if (_hasFirstFrame)
        {
            return;
        }

        _hasFirstFrame = true;
        if (_request is { } request && CurrentMpv is { } mpv)
        {
            App.Store.RecordPlayback(new HistoryRecord
            {
                MediaId = request.Media.Id,
                SourceId = request.Source.Id,
                SourceLabel = request.Source.SourceLabel,
                ProviderName = request.Source.ProviderName,
                SizeText = request.Source.SizeText,
                CloudLength = request.CloudLength,
                Season = request.Season,
                Episode = request.Episode,
                PositionSeconds = mpv.Position,
                DurationSeconds = mpv.Duration,
                WatchedAt = DateTimeOffset.Now,
            });
        }

        LoadingLayer.Visibility = Visibility.Collapsed;
        PlayPauseButton.IsEnabled = true;
        SeekSlider.IsEnabled = true;
        _ = TryAutoSelectChineseSubtitleAsync();
    }

    // ----------------------------------------------------------- subtitles / tracks

    private async void TracksFlyout_Opening(object? sender, object e)
    {
        await RefreshTracksAsync();
    }

    private async Task RefreshTracksAsync()
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            TracksStatusText.Text = "播放器还没有准备好。";
            return;
        }

        try
        {
            var tracks = await mpv.GetTracksAsync();
            var subtitles = tracks.Where(track => track.Type == "sub").ToList();
            var audios = tracks.Where(track => track.Type == "audio").ToList();

            _settingTrackCombos = true;
            try
            {
                SubtitleCombo.Items.Clear();
                SubtitleCombo.Items.Add(new ComboBoxItem { Content = "关闭字幕", Tag = null });
                foreach (var track in subtitles)
                {
                    var label = !string.IsNullOrWhiteSpace(track.Title)
                        ? track.Title!
                        : !string.IsNullOrWhiteSpace(track.Language)
                            ? track.Language!
                            : "字幕";
                    if (track.IsExternal)
                    {
                        label += "（外挂）";
                    }

                    SubtitleCombo.Items.Add(new ComboBoxItem { Content = label, Tag = track.Id });
                }

                var selectedSubtitle = subtitles.FirstOrDefault(track => track.Selected);
                SubtitleCombo.SelectedIndex = selectedSubtitle is null
                    ? 0
                    : Math.Max(0, subtitles.IndexOf(selectedSubtitle) + 1);

                AudioCombo.Items.Clear();
                foreach (var track in audios)
                {
                    var label = !string.IsNullOrWhiteSpace(track.Title)
                        ? track.Title!
                        : !string.IsNullOrWhiteSpace(track.Language)
                            ? track.Language!
                            : "音轨";
                    if (!string.IsNullOrWhiteSpace(track.Codec))
                    {
                        label += " · " + track.Codec;
                    }

                    AudioCombo.Items.Add(new ComboBoxItem { Content = label, Tag = track.Id });
                }

                var selectedAudio = audios.FirstOrDefault(track => track.Selected);
                AudioCombo.SelectedIndex = selectedAudio is null
                    ? -1
                    : audios.IndexOf(selectedAudio);
            }
            finally
            {
                _settingTrackCombos = false;
            }

            _subtitleDelay = await mpv.GetSubtitleDelayAsync();
            UpdateSubtitleDelayText();
            TracksStatusText.Text = subtitles.Count == 0 && audios.Count == 0
                ? "这个片源没有可列出的音轨或字幕。"
                : $"字幕 {subtitles.Count} 条 · 音轨 {audios.Count} 条";
        }
        catch (Exception ex)
        {
            TracksStatusText.Text = "读取轨道失败：" + ex.Message;
        }
    }

    private async void SubtitleCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_settingTrackCombos || CurrentMpv is null)
        {
            return;
        }

        if (SubtitleCombo.SelectedItem is ComboBoxItem { Tag: int id })
        {
            BeginSubtitleChoice();
            var mpv = CurrentMpv;
            if (await mpv.SelectTrackAsync("sub", id))
            {
                await mpv.SetSubtitleSpeedAsync(1);
            }
        }
        else if (SubtitleCombo.SelectedIndex == 0)
        {
            BeginSubtitleChoice();
            await CurrentMpv.SelectTrackAsync("sub", null);
        }
    }

    private async void AudioCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_settingTrackCombos || CurrentMpv is null)
        {
            return;
        }

        if (AudioCombo.SelectedItem is ComboBoxItem { Tag: int id })
        {
            await CurrentMpv.SelectTrackAsync("audio", id);
        }
    }

    private async void SpeedCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_settingTrackCombos || CurrentMpv is null)
        {
            return;
        }

        if (SpeedCombo.SelectedItem is ComboBoxItem { Tag: string value } &&
            double.TryParse(value, System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture, out var speed))
        {
            await CurrentMpv.SetSpeedAsync(speed);
            App.Store.State.Settings.PlaybackSpeed = speed;
            App.Store.Save();
        }
    }

    private async void VolumeSlider_ValueChanged(object sender, Microsoft.UI.Xaml.Controls.Primitives.RangeBaseValueChangedEventArgs e)
    {
        if (_settingTrackCombos || CurrentMpv is null)
        {
            return;
        }

        await CurrentMpv.SetVolumeAsync(e.NewValue);
        App.Store.State.Settings.PlaybackVolume = e.NewValue;
        App.Store.Save();
    }

    private static int FindSpeedIndex(double speed)
    {
        var values = new[] { 0.75, 1, 1.25, 1.5, 2 };
        var index = Array.FindIndex(values, value => Math.Abs(value - speed) < 0.01);
        return index >= 0 ? index : 1;
    }

    private void UpdateSubtitleDelayText()
    {
        SubtitleDelayText.Text = $"字幕延迟：{_subtitleDelay:+0.0;-0.0;0.0} 秒";
    }

    private async Task AdjustSubtitleDelayAsync(double delta, bool reset = false)
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        var target = reset ? 0 : Math.Clamp(Math.Round(_subtitleDelay + delta, 1), -60, 60);
        if (await mpv.SetSubtitleDelayAsync(target))
        {
            _subtitleDelay = target;
            UpdateSubtitleDelayText();
        }
    }

    private async void SubtitleEarlier_Click(object sender, RoutedEventArgs e) =>
        await AdjustSubtitleDelayAsync(-0.1);

    private async void SubtitleLater_Click(object sender, RoutedEventArgs e) =>
        await AdjustSubtitleDelayAsync(0.1);

    private async void SubtitleReset_Click(object sender, RoutedEventArgs e) =>
        await AdjustSubtitleDelayAsync(0, reset: true);

    private async void AutoAlignSubtitle_Click(object sender, RoutedEventArgs e)
    {
        var session = _session;
        var mpv = session?.Player;
        var mediaUrl = session?.BackgroundMediaUrl ?? session?.MediaUrl;
        var choice = _subtitleChoice;
        var generation = _generation;
        SubtitleAlignmentStatusText.Visibility = Visibility.Visible;
        if (mpv is null || string.IsNullOrWhiteSpace(mediaUrl))
        {
            SubtitleAlignmentStatusText.Text = "当前没有可用于音频分析的片源。";
            return;
        }

        string? subtitlePath;
        try
        {
            var track = (await mpv.GetTracksAsync()).FirstOrDefault(track => track.Type == "sub" && track.Selected);
            subtitlePath = track is { IsExternal: true } ? track.ExternalPath : null;
        }
        catch (Exception)
        {
            SubtitleAlignmentStatusText.Text = "无法读取当前字幕轨。";
            return;
        }

        if (generation != _generation || choice != _subtitleChoice)
        {
            return;
        }

        if (string.IsNullOrWhiteSpace(subtitlePath) || !File.Exists(subtitlePath))
        {
            SubtitleAlignmentStatusText.Text = "请选中一个可读取的本地或在线字幕文件。";
            return;
        }

        try { _alignCts?.Cancel(); } catch { }
        _alignCts?.Dispose();
        _alignCts = new CancellationTokenSource();
        var token = _alignCts.Token;
        AutoAlignSubtitleButton.IsEnabled = false;
        SubtitleAlignmentStatusText.Text = "正在分析音频与字幕（最多前 10 分钟）…";
        try
        {
            var subtitleSpeed = await mpv.GetSubtitleSpeedAsync(token);
            var result = await SubtitleAlignmentService.AlignAsync(
                mediaUrl, subtitlePath, mpv.Duration, App.StorageRoot, subtitleSpeed, token);
            if (generation != _generation || token.IsCancellationRequested)
            {
                return;
            }

            if (!result.Success)
            {
                SubtitleAlignmentStatusText.Text = "未应用自动对齐：" + result.Message;
                return;
            }

            var target = Math.Clamp(Math.Round(result.ShiftSeconds, 2), -300, 300);
            if (!await mpv.SetSubtitleDelayAsync(target))
            {
                SubtitleAlignmentStatusText.Text = "已算出偏移，但 mpv 未能应用字幕延迟。";
                return;
            }

            _subtitleDelay = target;
            UpdateSubtitleDelayText();
            SubtitleAlignmentStatusText.Text = result.Message +
                $"，已应用字幕延迟 {target:+0.00;-0.00;0.00} 秒。";
            App.Log($"Subtitle aligned shift={target:0.00} confidence={result.Confidence:0.000}");
        }
        catch (OperationCanceledException)
        {
        }
        catch (Exception ex)
        {
            SubtitleAlignmentStatusText.Text = "自动对齐失败：" + ex.Message;
        }
        finally
        {
            AutoAlignSubtitleButton.IsEnabled = true;
        }
    }

    private async void AddSubtitleButton_Click(object sender, RoutedEventArgs e)
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        try
        {
            var picker = new FileOpenPicker
            {
                SuggestedStartLocation = PickerLocationId.Downloads,
                ViewMode = PickerViewMode.List,
            };
            foreach (var extension in SubtitleAlignmentService.FileTypes)
            {
                picker.FileTypeFilter.Add(extension);
            }

            WinRT.Interop.InitializeWithWindow.Initialize(
                picker,
                WinRT.Interop.WindowNative.GetWindowHandle(App.Shell));
            var file = await picker.PickSingleFileAsync();
            if (file is null || CurrentMpv != mpv)
            {
                return;
            }

            var choice = BeginSubtitleChoice();
            var path = file.Path;
            if (!await Task.Run(() => SubtitleAlignmentService.HasReadableCues(path)))
            {
                TracksStatusText.Text = "文件不可用或没有时间轴。请选择 SRT、ASS、SSA 或 VTT 字幕。";
                return;
            }

            if (choice != _subtitleChoice || CurrentMpv != mpv)
            {
                return;
            }

            if (!await mpv.AddSubtitleAsync(path, file.Name, "und"))
            {
                TracksStatusText.Text = "无法加载该字幕，原字幕已保留。";
                return;
            }
            await RefreshTracksAsync();
            TracksStatusText.Text = "已加载 " + file.Name;
        }
        catch (Exception)
        {
            TracksStatusText.Text = "加载字幕失败，请检查文件是否仍能读取。";
        }
    }

    private async void SearchOnlineSubtitlesButton_Click(object sender, RoutedEventArgs e)
    {
        var media = _request?.Media;
        if (media is null)
        {
            return;
        }

        if (string.IsNullOrWhiteSpace(media.ImdbId))
        {
            OnlineSubtitleStatusText.Text = "这部影片没有 IMDb 编号，无法搜索在线字幕。";
            OnlineSubtitleStatusText.Visibility = Visibility.Visible;
            return;
        }

        SearchOnlineSubtitlesButton.IsEnabled = false;
        OnlineSubtitleStatusText.Text = "正在搜索 OpenSubtitles 在线字幕…";
        OnlineSubtitleStatusText.Visibility = Visibility.Visible;
        OnlineSubtitleCombo.Visibility = Visibility.Collapsed;
        LoadOnlineSubtitleButton.Visibility = Visibility.Collapsed;
        try
        {
            var subtitles = await OnlineSubtitleService.SearchAsync(
                media, _request?.Season ?? 0, _request?.Episode ?? 0);
            _onlineSubtitles = subtitles;
            OnlineSubtitleCombo.Items.Clear();
            foreach (var subtitle in subtitles)
            {
                OnlineSubtitleCombo.Items.Add(new ComboBoxItem
                {
                    Content = subtitle.DisplayText,
                    Tag = subtitle,
                });
            }

            OnlineSubtitleStatusText.Text = subtitles.Count == 0
                ? "没有找到在线字幕。"
                : $"找到 {subtitles.Count} 条在线字幕（中文优先）；选一条后下载并加载。";
            OnlineSubtitleCombo.Visibility = subtitles.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
            LoadOnlineSubtitleButton.Visibility = subtitles.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
            if (subtitles.Count > 0)
            {
                OnlineSubtitleCombo.SelectedIndex = 0;
            }
        }
        catch (Exception ex)
        {
            OnlineSubtitleStatusText.Text = "在线字幕搜索失败：" + ex.Message;
            OnlineSubtitleStatusText.Visibility = Visibility.Visible;
        }
        finally
        {
            SearchOnlineSubtitlesButton.IsEnabled = true;
        }
    }

    private async void LoadOnlineSubtitleButton_Click(object sender, RoutedEventArgs e)
    {
        if (OnlineSubtitleCombo.SelectedItem is not ComboBoxItem { Tag: OnlineSubtitle subtitle })
        {
            return;
        }

        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        var choice = BeginSubtitleChoice();
        LoadOnlineSubtitleButton.IsEnabled = false;
        OnlineSubtitleStatusText.Text = "正在下载并加载在线字幕…";
        OnlineSubtitleStatusText.Visibility = Visibility.Visible;
        try
        {
            var path = await OnlineSubtitleService.DownloadAsync(subtitle, App.StorageRoot);
            if (choice != _subtitleChoice || CurrentMpv != mpv)
            {
                return;
            }
            var title = string.IsNullOrWhiteSpace(subtitle.FileName) ? "在线字幕" : subtitle.FileName;
            if (!await mpv.AddSubtitleAsync(path, title, subtitle.Language))
            {
                OnlineSubtitleStatusText.Text = "mpv 未能加载这条在线字幕。";
                return;
            }

            await RefreshTracksAsync();
            OnlineSubtitleStatusText.Text = "已加载在线字幕：" + subtitle.DisplayText;
            if (choice != _subtitleChoice) return;
            var fpsAlignment = await ApplySubtitleFpsAlignmentAsync(mpv, subtitle);
            if (fpsAlignment.Ratio > 0)
            {
                OnlineSubtitleStatusText.Text +=
                    $"；字幕 {subtitle.Fps:0.###} FPS / 视频 {fpsAlignment.VideoFps:0.###} FPS，已自动缩放字幕时间 ×{fpsAlignment.Ratio:0.####}";
            }
        }
        catch (Exception ex)
        {
            OnlineSubtitleStatusText.Text = "在线字幕加载失败：" + ex.Message;
        }
        finally
        {
            LoadOnlineSubtitleButton.IsEnabled = true;
        }
    }

    private async Task TryAutoSelectChineseSubtitleAsync()
    {
        if (_autoSubtitleTried || _manualSubtitle)
        {
            return;
        }

        _autoSubtitleTried = true;
        var choice = _subtitleChoice;
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        try
        {
            var tracks = await mpv.GetTracksAsync();
            if (choice != _subtitleChoice || tracks.Any(track => track.Type == "sub" && track.Selected))
            {
                return;
            }

            var chinese = tracks.FirstOrDefault(track => track.Type == "sub" && IsChineseTrack(track));
            if (chinese is not null)
            {
                await mpv.SelectTrackAsync("sub", chinese.Id);
                return;
            }

            if (!App.Store.State.Settings.AutoAlignSubtitles ||
                _request?.Media is not { } media ||
                string.IsNullOrWhiteSpace(media.ImdbId))
            {
                return;
            }

            var subtitles = await OnlineSubtitleService.SearchAsync(
                media, _request.Season, _request.Episode);
            var best = PickBestOnlineSubtitle(subtitles, _request?.Source.FileName);
            if (best is null || choice != _subtitleChoice)
            {
                return;
            }

            var path = await OnlineSubtitleService.DownloadAsync(best, App.StorageRoot);
            if (choice == _subtitleChoice && CurrentMpv == mpv &&
                await mpv.AddSubtitleAsync(path, "自动匹配字幕", best.Language) && choice == _subtitleChoice)
            {
                _autoSubtitleLoaded = true;
                OnlineSubtitleStatusText.Text = "已自动加载字幕：" + best.DisplayText;
                OnlineSubtitleStatusText.Visibility = Visibility.Visible;
                await RefreshTracksAsync();
                if (choice != _subtitleChoice) return;
                var fpsAlignment = await ApplySubtitleFpsAlignmentAsync(mpv, best);
                if (fpsAlignment.Ratio > 0)
                {
                    OnlineSubtitleStatusText.Text +=
                        $"；字幕 {best.Fps:0.###} FPS / 视频 {fpsAlignment.VideoFps:0.###} FPS，已自动缩放字幕时间 ×{fpsAlignment.Ratio:0.####}";
                }
                App.Log("Auto subtitle loaded");
            }
        }
        catch
        {
            // Auto-selection is best-effort; the user can still pick a track manually.
        }
    }

    private static bool IsChineseTrack(MpvTrack track)
    {
        var lang = (track.Language ?? string.Empty).ToLowerInvariant();
        if (lang is "zh" or "zho" or "chi" or "chs" or "cht" ||
            lang.StartsWith("zh-", StringComparison.Ordinal) ||
            lang.StartsWith("zh_", StringComparison.Ordinal))
        {
            return true;
        }

        var title = track.Title ?? string.Empty;
        return title.Contains("中文", StringComparison.Ordinal) ||
               title.Contains("简体", StringComparison.Ordinal) ||
               title.Contains("繁体", StringComparison.Ordinal) ||
               title.Contains("中字", StringComparison.Ordinal) ||
               title.Contains("中英", StringComparison.Ordinal) ||
               title.Contains("Chinese", StringComparison.OrdinalIgnoreCase);
    }

    private void ShowPlaybackError(string message)
    {
        _lastError = message;
        LoadingLayer.Visibility = Visibility.Visible;
        LoadingRing.IsActive = false;
        LoadingTitle.Text = "无法开始播放";
        LoadingDetail.Text = message;
        RetryButton.Visibility = Visibility.Visible;
        PlayPauseButton.IsEnabled = false;
        SeekSlider.IsEnabled = false;
        StatusText.Text = "播放失败";
        App.Log("Player error");
    }

    private void StartSeekTimer()
    {
        _seekTimer ??= DispatcherQueue.CreateTimer();
        _seekTimer.Interval = TimeSpan.FromMilliseconds(250);
        _seekTimer.IsRepeating = false;
        _seekTimer.Tick -= SeekTimer_Tick;
        _seekTimer.Tick += SeekTimer_Tick;
        _seekTimer.Stop();
        _seekTimer.Start();
    }

    private async void SeekTimer_Tick(DispatcherQueueTimer sender, object args)
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        try
        {
            await mpv.SeekAsync(_pendingSeek);
        }
        catch
        {
            // The page may be navigating away while the seek is in flight.
        }
    }

    private void SeekSlider_ValueChanged(object sender, RangeBaseValueChangedEventArgs e)
    {
        if (_updatingSlider || CurrentMpv is null)
        {
            return;
        }

        _pendingSeek = e.NewValue;
        StartSeekTimer();
    }

    private void SeekSlider_PointerPressed(object sender, PointerRoutedEventArgs e)
    {
        _draggingSlider = true;
    }

    private void SeekSlider_PointerReleased(object sender, PointerRoutedEventArgs e)
    {
        _draggingSlider = false;
        if (CurrentMpv is null)
        {
            return;
        }

        _pendingSeek = SeekSlider.Value;
        _seekTimer?.Stop();
        _ = CurrentMpv.SeekAsync(_pendingSeek);
    }

    private async void PlayPause_Click(object sender, RoutedEventArgs e)
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        await mpv.TogglePauseAsync();
        PlayPauseIcon.Glyph = mpv.IsPaused || mpv.Ended ? PlayGlyph : PauseGlyph;
    }

    private void VideoHost_SizeChanged(object sender, SizeChangedEventArgs e)
    {
        if (CurrentMpv is not null && TryGetVideoBounds(out var x, out var y, out var width, out var height))
        {
            CurrentMpv.UpdateBounds(x, y, width, height);
        }
    }

    private async Task<bool> WaitForVideoBoundsAsync(CancellationToken token)
    {
        for (var i = 0; i < 20; i++)
        {
            if (TryGetVideoBounds(out _, out _, out _, out _))
            {
                return true;
            }

            await Task.Delay(100, token);
        }

        return false;
    }

    private static OnlineSubtitle? PickBestOnlineSubtitle(
        IReadOnlyList<OnlineSubtitle> subtitles, string? videoFileName)
    {
        if (subtitles.Count == 0)
        {
            return null;
        }

        var chinese = subtitles.Where(subtitle => subtitle.LanguageLabel == "中文").ToList();
        var pool = chinese.Count > 0 ? chinese : subtitles.ToList();
        var videoTokens = ReleaseTokens(videoFileName);
        if (videoTokens.Count == 0 || pool.Count == 1)
        {
            return pool[0];
        }

        return pool
            .OrderByDescending(subtitle => ReleaseTokens(subtitle.ReleaseName + " " + subtitle.FileName)
                .Count(videoTokens.Contains))
            .First();
    }

    private static HashSet<string> ReleaseTokens(string? text)
    {
        var tokens = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var token in (text ?? string.Empty).Split(
                     ['.', ' ', '_', '-', '[', ']', '(', ')', '{', '}'], StringSplitOptions.RemoveEmptyEntries))
        {
            if (token.Length >= 3)
            {
                tokens.Add(token);
            }
        }

        return tokens;
    }

    private async Task<(double Ratio, double VideoFps)> ApplySubtitleFpsAlignmentAsync(
        MpvPlaybackSession mpv, OnlineSubtitle subtitle)
    {
        if (subtitle.Fps <= 1)
        {
            return (0, 0);
        }

        var choice = _subtitleChoice;
        var videoFps = await mpv.GetVideoFpsAsync();
        if (choice != _subtitleChoice || CurrentMpv != mpv || videoFps <= 1 || videoFps > 240)
        {
            return (0, videoFps);
        }

        var ratio = subtitle.Fps / videoFps;
        if (Math.Abs(ratio - 1) < 0.01 || ratio < 0.8 || ratio > 1.25)
        {
            return (0, videoFps);
        }

        var applied = await mpv.SetSubtitleSpeedAsync(ratio);
        if (applied)
        {
            App.Log($"Subtitle FPS alignment: subtitle={subtitle.Fps:0.###} video={videoFps:0.###} ratio={ratio:0.####}");
        }

        return applied ? (ratio, videoFps) : (0, videoFps);
    }

    private bool TryGetVideoBounds(out int x, out int y, out int width, out int height)
    {
        x = y = width = height = 0;
        if (VideoHost.XamlRoot is null || VideoHost.ActualWidth < 2 || VideoHost.ActualHeight < 2)
        {
            return false;
        }

        var transform = VideoHost.TransformToVisual(null);
        var point = transform.TransformPoint(new Point(0, 0));
        var scale = VideoHost.XamlRoot.RasterizationScale;
        x = (int)Math.Round(point.X * scale);
        y = (int)Math.Round(point.Y * scale);
        width = (int)Math.Round(VideoHost.ActualWidth * scale);
        height = (int)Math.Round(VideoHost.ActualHeight * scale);
        return width > 0 && height > 0;
    }

    /// <summary>
    /// Called by App.ShutdownAsync after the window close was cancelled. The
    /// PlaybackManager waits for the whole setup/cleanup chain, including a
    /// player or torrent that was attached after the cancel request.
    /// </summary>
    public async Task ShutdownAsync()
    {
        SaveLastPosition();
        _generation++;
        _subtitleChoice++;
        _alignCts?.Cancel();
        _alignCts?.Dispose();
        _alignCts = null;
        _timer?.Stop();
        _seekTimer?.Stop();

        var session = _session;
        _session = null;
        if (session is not null)
        {
            await App.Playback.EndAsync(session);
        }

        SetFullScreen(false);
    }

    private void Back_Click(object sender, RoutedEventArgs e) => App.Shell.GoBack("home");

    private void FullScreenButton_Click(object sender, RoutedEventArgs e) => SetFullScreen(!_isFullScreen);

    private void SetFullScreen(bool fullScreen)
    {
        if (fullScreen == _isFullScreen)
        {
            return;
        }

        try
        {
            App.Shell.AppWindow.SetPresenter(
                fullScreen
                    ? Microsoft.UI.Windowing.AppWindowPresenterKind.FullScreen
                    : Microsoft.UI.Windowing.AppWindowPresenterKind.Overlapped);
            _isFullScreen = fullScreen;
            ToolTipService.SetToolTip(FullScreenButton, fullScreen ? "退出全屏" : "全屏");
            FullScreenButtonText.Text = fullScreen ? "退出全屏" : "全屏";
            PlayerRoot.Margin = fullScreen ? new Thickness(0) : _normalRootMargin;
            VideoFrame.CornerRadius = fullScreen ? new CornerRadius(0) : new CornerRadius(16);
            VideoFrame.BorderThickness = fullScreen ? new Thickness(0) : new Thickness(1);
            App.Shell.SetPlayerFullScreenChrome(fullScreen);
            _fullScreenChromeTimer?.Stop();
            _fullScreenChromeVisible = false;
            ApplyFullScreenChromeVisibility();
        }
        catch (Exception ex)
        {
            App.Log("Fullscreen toggle failed: " + ex.GetType().Name);
        }
    }

    /// <summary>
    /// True fullscreen: the video fills the display and every XAML control row
    /// is collapsed. Moving the pointer reveals the regular header/seek rows;
    /// they hide again after 3 seconds of no pointer movement. F11 / Esc /
    /// double-click always leave fullscreen, Space / ← / → stay available.
    /// </summary>
    private void ApplyFullScreenChromeVisibility()
    {
        var show = !_isFullScreen || _fullScreenChromeVisible;
        var visibility = show ? Visibility.Visible : Visibility.Collapsed;
        PlayerHeader.Visibility = visibility;
        SeekRow.Visibility = visibility;
        BottomInfoRow.Visibility = visibility;
    }

    private void PlayerRoot_PointerMoved(object sender, PointerRoutedEventArgs e)
    {
        if (_isFullScreen)
        {
            RevealFullScreenChrome();
        }
    }

    private void RevealFullScreenChrome()
    {
        if (!_isFullScreen)
        {
            return;
        }

        if (!_fullScreenChromeVisible)
        {
            _fullScreenChromeVisible = true;
            ApplyFullScreenChromeVisibility();
        }

        if (_fullScreenChromeTimer is null)
        {
            _fullScreenChromeTimer = DispatcherQueue.CreateTimer();
            _fullScreenChromeTimer.Interval = TimeSpan.FromSeconds(3);
            _fullScreenChromeTimer.IsRepeating = false;
            _fullScreenChromeTimer.Tick += (_, _) =>
            {
                if (!_isFullScreen)
                {
                    return;
                }

                _fullScreenChromeVisible = false;
                ApplyFullScreenChromeVisibility();
            };
        }

        _fullScreenChromeTimer.Stop();
        _fullScreenChromeTimer.Start();
    }

    internal void RevealFullScreenChromeForSmoke() => RevealFullScreenChrome();

    internal bool FullScreenChromeVisibleForSmoke => _fullScreenChromeVisible;

    internal bool ToggleFullScreenForSmoke()
    {
        var requested = !_isFullScreen;
        SetFullScreen(requested);
        App.Log($"ToggleFullScreenForSmoke requested={requested} stored={_isFullScreen} presenter={App.Shell.AppWindow.Presenter.Kind}");
        return _isFullScreen;
    }

    private bool SetFullScreenAndGetState(bool fullScreen)
    {
        SetFullScreen(fullScreen);
        return _isFullScreen;
    }

    internal bool IsFullScreenForSmoke => _isFullScreen;

    internal bool FullScreenLayoutForSmoke =>
        _isFullScreen && PlayerHeader.Visibility == Visibility.Collapsed &&
        SeekRow.Visibility == Visibility.Collapsed && BottomInfoRow.Visibility == Visibility.Collapsed &&
        PlayerRoot.Margin == new Thickness(0) && VideoFrame.CornerRadius == new CornerRadius(0) &&
        VideoFrame.BorderThickness == new Thickness(0);

    internal double VideoHostWidthForSmoke => VideoHost.ActualWidth;

    private async void FullScreenShortcut_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        if (sender.Key is Windows.System.VirtualKey.Space or
            Windows.System.VirtualKey.Left or
            Windows.System.VirtualKey.Right)
        {
            var mpv = CurrentMpv;
            if (mpv is null)
            {
                return;
            }

            args.Handled = true;
            if (sender.Key == Windows.System.VirtualKey.Space)
            {
                await mpv.TogglePauseAsync();
                PlayPauseIcon.Glyph = mpv.IsPaused || mpv.Ended ? PlayGlyph : PauseGlyph;
            }
            else
            {
                var delta = sender.Key == Windows.System.VirtualKey.Left ? -5 : 5;
                await mpv.SeekAsync(mpv.Position + delta);
            }

            return;
        }

        if (sender.Key == Windows.System.VirtualKey.Escape)
        {
            if (!_isFullScreen)
            {
                return;
            }

            args.Handled = true;
            SetFullScreen(false);
            return;
        }

        args.Handled = true;
        SetFullScreen(!_isFullScreen);
    }

    private async void VideoHost_Tapped(object sender, TappedRoutedEventArgs e)
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return;
        }

        await mpv.TogglePauseAsync();
        PlayPauseIcon.Glyph = mpv.IsPaused || mpv.Ended ? PlayGlyph : PauseGlyph;
    }

    private void VideoHost_DoubleTapped(object sender, DoubleTappedRoutedEventArgs e) =>
        SetFullScreen(!_isFullScreen);

    private void ChooseSource_Click(object sender, RoutedEventArgs e)
    {
        if (_request is not null)
        {
            App.Shell.Navigate("detail", _request.Media.Id);
            App.Shell.RemovePreviousPlayerFromBackStack();
        }
    }

    private async void RetryButton_Click(object sender, RoutedEventArgs e)
    {
        if (_request is not null)
        {
            await RunPlaybackAsync(_request);
        }
    }

    private static string FormatRate(double bytesPerSecond) =>
        bytesPerSecond >= 1024 * 1024
            ? $"{bytesPerSecond / 1024 / 1024:0.0} MB/s"
            : $"{bytesPerSecond / 1024:0} KB/s";

    private static string FormatTime(double seconds)
    {
        if (double.IsNaN(seconds) || double.IsInfinity(seconds) || seconds <= 0)
        {
            return "0:00";
        }

        var time = TimeSpan.FromSeconds(seconds);
        return time.TotalHours >= 1
            ? $"{(int)time.TotalHours}:{time.Minutes:00}:{time.Seconds:00}"
            : $"{time.Minutes}:{time.Seconds:00}";
    }

    internal bool HasFirstFrameForSmoke => _hasFirstFrame;

    internal bool IsPlayingForSmoke => CurrentMpv is not null && !CurrentMpv.HasExited && _hasFirstFrame;

    internal double PositionForSmoke => CurrentMpv?.Position ?? 0;

    internal double DurationForSmoke => CurrentMpv?.Duration ?? 0;

    internal string StatusForSmoke => StatusText.Text;

    internal string? ErrorForSmoke => _lastError;

    internal async Task<bool> AddExternalSubtitleForSmokeAsync(string path)
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return false;
        }

        var ok = await mpv.AddSubtitleAsync(path, "CloudTV 外挂字幕", "chi");
        if (!ok)
        {
            return false;
        }

        var tracks = await mpv.GetTracksAsync();
        return tracks.Any(track => track.Type == "sub" && track.IsExternal && track.Selected);
    }

    internal async Task<(int SubtitleTracks, bool SubtitleSelected, double Delay)> SubtitleStateForSmokeAsync()
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return (0, false, 0);
        }

        var tracks = await mpv.GetTracksAsync();
        return (
            tracks.Count(track => track.Type == "sub"),
            tracks.Any(track => track.Type == "sub" && track.Selected),
            await mpv.GetSubtitleDelayAsync());
    }

    internal async Task<int> AudioTrackCountForSmokeAsync()
    {
        var mpv = CurrentMpv;
        return mpv is null ? 0 : (await mpv.GetTracksAsync()).Count(track => track.Type == "audio");
    }

    internal async Task<bool> SetSubtitleDelayForSmokeAsync(double seconds)
    {
        var mpv = CurrentMpv;
        if (mpv is null || !await mpv.SetSubtitleDelayAsync(seconds))
        {
            return false;
        }

        var actual = await mpv.GetSubtitleDelayAsync();
        _subtitleDelay = actual;
        UpdateSubtitleDelayText();
        return Math.Abs(actual - seconds) < 0.06;
    }

    internal async Task<bool> SetSpeedForSmokeAsync(double speed)
    {
        var mpv = CurrentMpv;
        if (mpv is null || !await mpv.SetSpeedAsync(speed))
        {
            return false;
        }

        return Math.Abs(await mpv.GetSpeedAsync() - speed) < 0.02;
    }

    internal async Task<double> GetSpeedForSmokeAsync() =>
        CurrentMpv is null ? 0 : await CurrentMpv.GetSpeedAsync();

    internal async Task<bool> SetVolumeForSmokeAsync(double volume)
    {
        var mpv = CurrentMpv;
        if (mpv is null || !await mpv.SetVolumeAsync(volume))
        {
            return false;
        }

        return Math.Abs(await mpv.GetVolumeAsync() - volume) < 0.5;
    }

    internal async Task<double> GetVolumeForSmokeAsync() =>
        CurrentMpv is null ? 0 : await CurrentMpv.GetVolumeAsync();

    internal async Task<(int Total, int Chinese)> SearchOnlineSubtitlesForSmokeAsync()
    {
        var media = _request?.Media;
        if (media is null)
        {
            return (0, 0);
        }

        var subtitles = await OnlineSubtitleService.SearchAsync(
            media, _request?.Season ?? 0, _request?.Episode ?? 0);
        _onlineSubtitles = subtitles;
        return (subtitles.Count, subtitles.Count(subtitle => subtitle.LanguageLabel == "中文"));
    }

    internal bool AutoSubtitleLoadedForSmoke => _autoSubtitleLoaded;

    internal async Task<bool> ApplyFirstOnlineSubtitleForSmokeAsync()
    {
        var subtitle = PickBestOnlineSubtitle(_onlineSubtitles, _request?.Source.FileName);
        var mpv = CurrentMpv;
        if (subtitle is null || mpv is null)
        {
            return false;
        }

        var path = await OnlineSubtitleService.DownloadAsync(subtitle, App.StorageRoot);
        if (!await mpv.AddSubtitleAsync(path, "在线字幕测试", "zho"))
        {
            return false;
        }

        var tracks = await mpv.GetTracksAsync();
        return tracks.Any(track => track.Type == "sub" && track.IsExternal && track.Selected);
    }

    internal async Task<bool> TestSubtitleFpsAlignmentForSmokeAsync()
    {
        var mpv = CurrentMpv;
        if (mpv is null)
        {
            return false;
        }

        var videoFps = await mpv.GetVideoFpsAsync();
        if (videoFps <= 1)
        {
            return false;
        }

        var fake = new OnlineSubtitle { Id = "smoke", Url = "https://example.invalid/smoke.srt", Fps = videoFps * 0.96 };
        var alignment = await ApplySubtitleFpsAlignmentAsync(mpv, fake);
        var actual = await mpv.GetSubtitleSpeedAsync();
        await mpv.SetSubtitleSpeedAsync(1);
        return alignment.Ratio > 0 && Math.Abs(actual - alignment.Ratio) < 0.005;
    }
}
