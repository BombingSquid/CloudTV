using CloudTv.Desktop.Models;
using CloudTv.Desktop.Services;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;
using System.Text.RegularExpressions;
using Windows.UI;

namespace CloudTv.Desktop.Pages;

public sealed partial class DetailPage : Page
{
    private MediaItem? _item;
    private List<SourceCandidate> _allSources = [];
    private List<SourceCandidate> _sources = [];
    private CancellationTokenSource? _sourceCts;
    private DispatcherQueueTimer? _noticeTimer;
    private bool _settingSelectors;
    private bool _sourceLoading;
    private string? _sourceError;
    private int _sourceGeneration;
    private CancellationTokenSource? _cloudShareCts;
    private int _cloudShareGeneration;
    private CancellationTokenSource? _cloudFilesCts;
    private int _cloudFilesGeneration;
    private bool _loadingSourceOrder;

    public DetailPage()
    {
        InitializeComponent();
    }

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);
        var id = e.Parameter as string;
        _item = App.Catalog.Find(id);
        if (_item is null && !string.IsNullOrWhiteSpace(id))
        {
            try
            {
                _item = await App.Online.GetDetailsAsync(id);
            }
            catch
            {
                _item = null;
            }

            if (_item is not null)
            {
                App.Catalog.RegisterOnline(_item);
            }
        }

        if (_item is null)
        {
            App.Shell.Navigate("home");
            return;
        }

        BindItem(_item);
        SetupSelectors(_item);
        UpdateCloudShareIdleState();
        SortCombo.SelectedIndex = 0;
        _loadingSourceOrder = true;
        try
        {
            SourceOrderCombo.SelectedIndex = App.Store.State.Settings.PreferCloudSources ? 1 : 0;
        }
        finally
        {
            _loadingSourceOrder = false;
        }

        ApplySourceOrder();
        await LoadPreferredSourcesAsync();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        base.OnNavigatedFrom(e);
        _sourceGeneration++;
        _sourceCts?.Cancel();
        _sourceCts?.Dispose();
        _sourceCts = null;
        _cloudShareGeneration++;
        _cloudShareCts?.Cancel();
        _cloudShareCts?.Dispose();
        _cloudShareCts = null;
        _cloudFilesGeneration++;
        _cloudFilesCts?.Cancel();
        _cloudFilesCts?.Dispose();
        _cloudFilesCts = null;
        _noticeTimer?.Stop();
    }

    private void BindItem(MediaItem item)
    {
        BackdropImage.Source = item.BackdropImage;
        PosterImage.Source = item.PosterImage;
        TitleText.Text = item.Title;
        OriginalText.Text = item.OriginalTitle;
        MetaText.Text = item.MetaLine;
        KindText.Text = item.KindLabel;
        RatingText.Text = item.RatingText;
        OverviewText.Text = item.Overview;
        GenreRepeater.ItemsSource = item.Genres;

        if (item.Cast.Count > 0)
        {
            CreditLabel.Text = "主演";
            CastText.Text = item.CastLine;
            CreditRow.Visibility = Visibility.Visible;
        }
        else if (item.Directors.Count > 0)
        {
            CreditLabel.Text = "导演";
            CastText.Text = string.Join(" / ", item.Directors);
            CreditRow.Visibility = Visibility.Visible;
        }
        else
        {
            CreditRow.Visibility = Visibility.Collapsed;
        }

        HighlightText.Text = item.Highlight;
        HighlightChip.Visibility = string.IsNullOrWhiteSpace(item.Highlight) ? Visibility.Collapsed : Visibility.Visible;
        EpisodeBadge.Visibility = Visibility.Collapsed;

        UpdateFavoriteUi();
    }

    private void SetupSelectors(MediaItem item)
    {
        _settingSelectors = true;
        try
        {
            SeasonBox.Items.Clear();
            EpisodeBox.Items.Clear();
            if (item.IsSeries)
            {
                EpisodeSelector.Visibility = Visibility.Visible;
                var seasons = item.SeasonCount > 0 ? item.SeasonCount : 10;
                for (var i = 1; i <= seasons; i++)
                {
                    SeasonBox.Items.Add(new ComboBoxItem { Content = $"第 {i} 季" });
                }

                for (var i = 1; i <= 30; i++)
                {
                    EpisodeBox.Items.Add(new ComboBoxItem { Content = $"第 {i} 集" });
                }

                SeasonBox.SelectedIndex = 0;
                EpisodeBox.SelectedIndex = 0;
            }
            else
            {
                EpisodeSelector.Visibility = Visibility.Collapsed;
                SeasonBox.SelectedIndex = -1;
                EpisodeBox.SelectedIndex = -1;
            }
        }
        finally
        {
            _settingSelectors = false;
        }
    }

    private int CurrentSeason => _item?.IsSeries == true ? Math.Max(1, SeasonBox.SelectedIndex + 1) : 0;
    private int CurrentEpisode => _item?.IsSeries == true ? Math.Max(1, EpisodeBox.SelectedIndex + 1) : 0;

    private async void EpisodeBox_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_settingSelectors || _item is null || !_item.IsSeries || SeasonBox.SelectedIndex < 0 || EpisodeBox.SelectedIndex < 0)
        {
            return;
        }

        await LoadPreferredSourcesAsync();
    }

    private async Task LoadSourcesAsync()
    {
        if (_item is null)
        {
            return;
        }

        _sourceCts?.Cancel();
        _sourceCts?.Dispose();
        var cts = new CancellationTokenSource();
        _sourceCts = cts;
        var generation = ++_sourceGeneration;

        var season = CurrentSeason;
        var episode = CurrentEpisode;
        _sourceLoading = true;
        _sourceError = null;
        _allSources = [];
        _sources = [];
        SourceRepeater.ItemsSource = null;
        UpdateSourceArea();

        try
        {
            var results = await SourceSearchService.SearchAsync(_item, season, episode, App.Store.State.Settings, cts.Token);
            if (generation != _sourceGeneration)
            {
                return;
            }

            _allSources = results.ToList();
            _sourceLoading = false;
            ApplySort();
            UpdateSourceArea();
        }
        catch (OperationCanceledException)
        {
            if (generation == _sourceGeneration)
            {
                _sourceLoading = false;
                UpdateSourceArea();
            }
        }
        catch (Exception ex)
        {
            if (generation != _sourceGeneration)
            {
                return;
            }

            _sourceLoading = false;
            _sourceError = ex.Message;
            UpdateSourceArea();
        }
    }

    private void ApplySort()
    {
        var bySeeders = SortCombo.SelectedIndex == 0;
        _sources = bySeeders
            ? _allSources.OrderByDescending(source => source.Seeders ?? -1).ThenByDescending(source => source.Score).ToList()
            : _allSources.OrderByDescending(source => source.Score).ThenByDescending(source => source.Seeders ?? -1).ToList();
        SourceRepeater.ItemsSource = _sources;
    }

    private void UpdateSourceArea()
    {
        var cloudFirst = App.Store.State.Settings.PreferCloudSources &&
                         PanSouShareService.AnyShareSearchEnabled(App.Store.State.Settings);
        SourceLoadingPanel.Visibility = _sourceLoading ? Visibility.Visible : Visibility.Collapsed;
        SourceErrorText.Visibility = !_sourceLoading && _sourceError is not null ? Visibility.Visible : Visibility.Collapsed;
        SourceEmptyText.Visibility = !_sourceLoading && _sourceError is null && _sources.Count == 0 && !cloudFirst
            ? Visibility.Visible
            : Visibility.Collapsed;
        SourceRepeater.Visibility = !_sourceLoading && _sources.Count > 0 ? Visibility.Visible : Visibility.Collapsed;

        if (_sourceError is not null)
        {
            SourceErrorText.Text = _sourceError;
        }

        if (_sourceLoading)
        {
            SourceStatusText.Text = _item?.IsSeries == true
                ? $"正在搜索真实片源（S{CurrentSeason:00}E{CurrentEpisode:00}）…"
                : "正在搜索真实片源（Torrentio + Knaben）…";
            SourceSubtitle.Text = "真实磁力搜索 · 正在获取候选";
            SourceHint.Text = "搜索中…";
            return;
        }

        if (_sourceError is not null)
        {
            SourceSubtitle.Text = "片源搜索失败";
            SourceHint.Text = string.Empty;
            return;
        }

        if (_sources.Count == 0)
        {
            if (cloudFirst)
            {
                SourceSubtitle.Text = "网盘优先：已自动搜索网盘分享；切到「磁力优先」后可搜索 BT 候选。";
                SourceHint.Text = "未搜索磁力";
            }
            else
            {
                SourceSubtitle.Text = "真实磁力搜索 · 0 个候选";
                SourceHint.Text = "0 个候选";
            }

            return;
        }

        SourceSubtitle.Text = SortCombo.SelectedIndex == 0
            ? $"真实磁力候选 · 共 {_sources.Count} 个 · 按做种数从高到低"
            : $"真实磁力候选 · 共 {_sources.Count} 个 · 按画质评分从高到低";
        SourceHint.Text = $"{_sources.Count} 个候选";
    }

    private void SortCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_item is null || _sourceLoading || _allSources.Count == 0)
        {
            return;
        }

        ApplySort();
        UpdateSourceArea();
    }

    private async void SourceOrderCombo_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_loadingSourceOrder)
        {
            return;
        }

        var preferCloud = SourceOrderCombo.SelectedIndex == 1;
        if (App.Store.State.Settings.PreferCloudSources == preferCloud)
        {
            ApplySourceOrder();
            return;
        }

        App.Store.State.Settings.PreferCloudSources = preferCloud;
        App.Store.Save();
        ApplySourceOrder();
        if (!preferCloud)
        {
            _cloudShareCts?.Cancel();
        }

        await LoadPreferredSourcesAsync();
    }

    /// <summary>
    /// "网盘优先" must not just move the cloud block above the magnet list:
    /// it should actually run the netdisk search instead of automatically
    /// querying Torrentio / Knaben. "磁力优先" keeps the old magnet-first flow.
    /// </summary>
    private async Task LoadPreferredSourcesAsync()
    {
        var settings = App.Store.State.Settings;
        if (settings.PreferCloudSources && PanSouShareService.AnyShareSearchEnabled(settings))
        {
            _sourceGeneration++;
            _sourceCts?.Cancel();
            _sourceCts?.Dispose();
            _sourceCts = null;
            _sourceLoading = false;
            _sourceError = null;
            _allSources = [];
            _sources = [];
            SourceRepeater.ItemsSource = null;
            UpdateSourceArea();
            await LoadCloudSharesAsync();
            return;
        }

        await LoadSourcesAsync();
    }

    private void ApplySourceOrder()
    {
        if (SourceSection.Children.Count != 15)
        {
            return;
        }

        var children = SourceSection.Children.ToList();
        var sourceGroup = children.Take(7).ToList();
        var divider = children[7];
        var cloudGroup = children.Skip(8).ToList();
        SourceSection.Children.Clear();
        if (App.Store.State.Settings.PreferCloudSources)
        {
            foreach (var child in cloudGroup)
            {
                SourceSection.Children.Add(child);
            }

            SourceSection.Children.Add(divider);
            foreach (var child in sourceGroup)
            {
                SourceSection.Children.Add(child);
            }
        }
        else
        {
            foreach (var child in sourceGroup)
            {
                SourceSection.Children.Add(child);
            }

            SourceSection.Children.Add(divider);
            foreach (var child in cloudGroup)
            {
                SourceSection.Children.Add(child);
            }
        }
    }

    private void Favorite_Click(object sender, RoutedEventArgs e)
    {
        if (_item is not null)
        {
            ToggleFavorite();
        }
    }

    private void ToggleFavorite()
    {
        if (_item is null)
        {
            return;
        }

        var nowFavorite = App.Store.ToggleFavorite(_item.Id);
        UpdateFavoriteUi();
        ShowNotice(
            nowFavorite ? $"已将《{_item.Title}》加入收藏" : $"已从收藏中移除《{_item.Title}》",
            nowFavorite ? InfoBarSeverity.Success : InfoBarSeverity.Informational);
    }

    private void UpdateFavoriteUi()
    {
        if (_item is null)
        {
            return;
        }

        var isFavorite = App.Store.IsFavorite(_item.Id);
        var accent = (Brush)Application.Current.Resources["AccentBrush"];
        var warm = (Brush)Application.Current.Resources["WarmBrush"];
        var primary = (Brush)Application.Current.Resources["TextPrimaryBrush"];

        FavoriteIcon.Glyph = isFavorite ? "\uE735" : "\uE734";
        FavoriteLabel.Text = isFavorite ? "已收藏" : "收藏";
        FavoriteIcon.Foreground = isFavorite ? warm : primary;
        FavoriteButton.Foreground = isFavorite ? accent : primary;
        FavoriteButton.Background = isFavorite
            ? (Brush)Application.Current.Resources["AccentSoftBrush"]
            : new SolidColorBrush(Color.FromArgb(255, 19, 32, 54));
        FavoriteButton.BorderBrush = isFavorite
            ? accent
            : new SolidColorBrush(Color.FromArgb(255, 42, 60, 89));
    }

    private void ShowNotice(string message, InfoBarSeverity severity)
    {
        Notice.Message = message;
        Notice.Severity = severity;
        Notice.IsOpen = true;

        _noticeTimer ??= DispatcherQueue.CreateTimer();
        _noticeTimer.Stop();
        _noticeTimer.Interval = TimeSpan.FromSeconds(3);
        _noticeTimer.IsRepeating = false;
        _noticeTimer.Tick -= NoticeTimer_Tick;
        _noticeTimer.Tick += NoticeTimer_Tick;
        _noticeTimer.Start();
    }

    private void NoticeTimer_Tick(DispatcherQueueTimer sender, object args)
    {
        Notice.IsOpen = false;
    }

    private void PlayTop_Click(object sender, RoutedEventArgs e)
    {
        if (_sources.Count > 0)
        {
            PlaySource(_sources[0]);
        }
    }

    private void SourcePlay_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: SourceCandidate source })
        {
            PlaySource(source);
        }
    }

    private void PlaySource(SourceCandidate source)
    {
        if (_item is null)
        {
            return;
        }

        App.Shell.Navigate("player", new PlaybackStartRequest(_item, source, CurrentSeason, CurrentEpisode));
    }

    private void Back_Click(object sender, RoutedEventArgs e) => App.Shell.GoBack("home");

    // --------------------------------------------------- PanSou cloud-share links

    private void UpdateCloudShareIdleState()
    {
        var any = PanSouShareService.AnyShareSearchEnabled(App.Store.State.Settings);
        SearchCloudSharesButton.IsEnabled = any;
        if (!any)
        {
            CloudShareSubtitle.Text = "网盘分享搜索已在设置中全部关闭。";
            CloudShareMessage.Text = "在「设置 → 片源搜索来源」中开启夸克网盘 / 百度中的至少一个。";
            CloudShareMessage.Visibility = Visibility.Visible;
        }
    }

    private async void SearchCloudShares_Click(object sender, RoutedEventArgs e) => await LoadCloudSharesAsync();

    private async Task LoadCloudSharesAsync()
    {
        if (_item is null)
        {
            return;
        }

        var settings = App.Store.State.Settings;
        if (!PanSouShareService.AnyShareSearchEnabled(settings))
        {
            UpdateCloudShareIdleState();
            return;
        }

        _cloudShareCts?.Cancel();
        _cloudShareCts?.Dispose();
        var cts = new CancellationTokenSource();
        _cloudShareCts = cts;
        var generation = ++_cloudShareGeneration;

        SearchCloudSharesButton.IsEnabled = false;
        CloudShareLoading.Visibility = Visibility.Visible;
        CloudShareMessage.Visibility = Visibility.Collapsed;
        CloudShareRepeater.ItemsSource = null;
        _cloudFilesGeneration++;
        _cloudFilesCts?.Cancel();
        _cloudFilesCts?.Dispose();
        _cloudFilesCts = null;
        CloudShareFilesLoading.Visibility = Visibility.Collapsed;
        CloudShareFilesPanel.Visibility = Visibility.Collapsed;
        CloudShareFilesRepeater.ItemsSource = null;
        CloudShareStatusText.Text = "正在搜索网盘分享，首次可能需要十余秒…";

        try
        {
            var shares = (await PanSouShareService.SearchAsync(_item, settings, App.StorageRoot, cts.Token)).ToList();
            if (generation != _cloudShareGeneration)
            {
                return;
            }

            CloudShareRepeater.ItemsSource = shares;
            CloudShareMessage.Text = shares.Count == 0
                ? "没有找到已开启网盘中的公开分享链接。可以稍后重试，或在设置中开启更多网盘。"
                : $"找到 {shares.Count} 条分享（PanSou）；点「播放」会自动转存并播放。";
            CloudShareMessage.Visibility = Visibility.Visible;
        }
        catch (OperationCanceledException)
        {
            if (generation != _cloudShareGeneration)
            {
                return;
            }

            CloudShareMessage.Text = "网盘分享搜索已取消。";
            CloudShareMessage.Visibility = Visibility.Visible;
        }
        catch (Exception ex)
        {
            if (generation != _cloudShareGeneration)
            {
                return;
            }

            CloudShareMessage.Text = "网盘分享搜索失败：" + ex.Message;
            CloudShareMessage.Visibility = Visibility.Visible;
        }
        finally
        {
            if (generation == _cloudShareGeneration)
            {
                CloudShareLoading.Visibility = Visibility.Collapsed;
                SearchCloudSharesButton.IsEnabled = PanSouShareService.AnyShareSearchEnabled(App.Store.State.Settings);
            }
        }
    }

    private async void CloudShareOpen_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: CloudShare share } &&
            Uri.TryCreate(share.Url, UriKind.Absolute, out var uri))
        {
            try
            {
                await Windows.System.Launcher.LaunchUriAsync(uri);
            }
            catch (Exception ex)
            {
                ShowNotice("无法打开分享页：" + ex.Message, InfoBarSeverity.Warning);
            }
        }
    }

    private async void CloudShareFiles_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: CloudShare share })
        {
            await LoadCloudFilesAsync(share);
            var files = (CloudShareFilesRepeater.ItemsSource as IEnumerable<CloudShareFile>)?.ToList() ?? [];
            if (files.Count == 0)
            {
                return;
            }

            var chosen = PickCloudShareFileForPlay(files);
            if (chosen is null)
            {
                return;
            }

            CloudShareFilesSubHeader.Text += $" · 已自动选择：{ShortTitle(chosen.Name, 36)}";
            await PlayCloudShareFileAsync(chosen);
        }
    }

    private CloudShareFile? PickCloudShareFileForPlay(IReadOnlyList<CloudShareFile> files)
    {
        if (_item?.IsSeries == true && CurrentEpisode > 0)
        {
            var episode = CurrentEpisode;
            var season = CurrentSeason;
            string[] patterns =
            [
                $"S{season:00}E{episode:00}",
                $"S{season}E{episode}",
                $"第{episode:00}集",
                $"第{episode}集",
            ];
            var matched = files.FirstOrDefault(file =>
                patterns.Any(pattern => file.Name.Contains(pattern, StringComparison.OrdinalIgnoreCase)));
            if (matched is not null)
            {
                return matched;
            }

            return files.OrderBy(file => file.Name, StringComparer.OrdinalIgnoreCase).FirstOrDefault();
        }

        return files.OrderByDescending(file => file.Size).FirstOrDefault();
    }

    private async void ImportShare_Click(object sender, RoutedEventArgs e) => await ImportManualShareAsync();

    private async void ManualShareBox_KeyDown(object sender, Microsoft.UI.Xaml.Input.KeyRoutedEventArgs e)
    {
        if (e.Key == Windows.System.VirtualKey.Enter)
        {
            e.Handled = true;
            await ImportManualShareAsync();
        }
    }

    private async Task ImportManualShareAsync()
    {
        var text = ManualShareBox.Text.Trim();
        if (text.Length == 0)
        {
            return;
        }

        var match = Regex.Match(text, @"https?://[^\s]+");
        if (!match.Success)
        {
            ShowNotice("没有找到有效的分享链接。", InfoBarSeverity.Warning);
            return;
        }

        var url = match.Value.TrimEnd('，', '。', '）', ')', ',', ';');
        string provider;
        if (url.Contains("pan.quark.cn", StringComparison.OrdinalIgnoreCase))
        {
            provider = "quark";
        }
        else if (url.Contains("pan.baidu.com", StringComparison.OrdinalIgnoreCase) ||
                 url.Contains("yun.baidu.com", StringComparison.OrdinalIgnoreCase))
        {
            provider = "baidu";
        }
        else
        {
            ShowNotice("目前只支持夸克网盘和百度网盘的分享链接。", InfoBarSeverity.Warning);
            return;
        }

        var password = string.Empty;
        if (Uri.TryCreate(url, UriKind.Absolute, out var uri))
        {
            foreach (var pair in uri.Query.TrimStart('?').Split('&', StringSplitOptions.RemoveEmptyEntries))
            {
                var parts = pair.Split('=', 2);
                if (parts.Length == 2 &&
                    (parts[0].Equals("pwd", StringComparison.OrdinalIgnoreCase) ||
                     parts[0].Equals("passcode", StringComparison.OrdinalIgnoreCase)))
                {
                    password = Uri.UnescapeDataString(parts[1]);
                }
            }
        }

        if (password.Length == 0)
        {
            var passwordMatch = Regex.Match(text, @"(?:提取码|密码|访问码)\s*[:：=]?\s*([A-Za-z0-9]{4})");
            if (passwordMatch.Success)
            {
                password = passwordMatch.Groups[1].Value;
            }
        }

        ManualShareBox.Text = string.Empty;
        await LoadCloudFilesAsync(new CloudShare
        {
            Provider = provider,
            Url = url,
            Password = password,
            Note = "手动导入的分享",
        });
    }

    private async void CloudShareFilePlay_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: CloudShareFile file })
        {
            await PlayCloudShareFileAsync(file);
        }
    }

    private async Task PlayCloudShareFileAsync(CloudShareFile file)
    {
        if (file.Provider is not ("quark" or "baidu"))
        {
            ShowNotice("目前只接入了夸克网盘和百度网盘的转存与播放。", InfoBarSeverity.Warning);
            return;
        }

        var provider = file.Provider;
        if (CloudCredentialStore.Get(provider) is null)
        {
            ShowNotice("请先到「设置 → 网盘连接」扫码登录对应网盘。", InfoBarSeverity.Warning);
            return;
        }

        if (_item is null || file.Share is null)
        {
            return;
        }

        CloudShareFilesStatusText.Text = provider == "baidu"
            ? $"正在转存到百度网盘 CloudTV 并获取播放地址：{ShortTitle(file.Name, 32)}…"
            : $"正在转存到 TVCloud 并获取播放地址：{ShortTitle(file.Name, 32)}…";
        CloudShareFilesLoading.Visibility = Visibility.Visible;
        try
        {
            var playbackUrl = string.Empty;
            var playbackFileName = file.Name;
            var playbackLength = file.Size;
            var playbackFileId = file.Fid;
            string? headerFields = null;
            if (provider == "quark")
            {
                var playback = await QuarkAccountService.PreparePlaybackAsync(file.Share, file);
                playbackUrl = playback.Url;
                playbackFileName = playback.FileName;
                playbackFileId = playback.FileId;
                headerFields = playback.HeaderFields;
                playbackLength = playback.Size > 0 ? playback.Size : playbackLength;
            }
            else
            {
                var playback = await BaiduAccountService.PreparePlaybackAsync(file.Share, file);
                playbackUrl = playback.Url;
                playbackFileName = playback.FileName;
                playbackFileId = playback.FileId;
                playbackLength = playback.Size;
            }

            var providerName = provider == "baidu" ? "百度网盘" : "夸克网盘";
            var source = new SourceCandidate
            {
                Id = provider + "-" + playbackFileId,
                ProviderId = provider,
                ProviderName = providerName,
                ProviderGlyph = provider == "baidu" ? "百" : "夸",
                ProviderColor = provider == "baidu" ? "#2932E1" : "#0E9F8A",
                FileName = playbackFileName,
                Tags = ["网盘", "已转存"],
                SizeText = file.SizeText,
                Audio = "音轨由播放器读取",
                Subtitle = "可加载字幕",
                Score = 0,
                Origin = providerName,
            };
            App.Shell.Navigate(
                "player",
                new PlaybackStartRequest(
                    _item,
                    source,
                    CurrentSeason,
                    CurrentEpisode,
                    playbackUrl,
                    playbackFileName,
                    headerFields,
                    DirectLength: playbackLength)
                {
                    Cloud = CloudPlaybackResolver.FromShareFile(file.Share, file),
                });
        }
        catch (Exception ex)
        {
            App.Log($"Cloud playback failed provider={provider} file={file.Name} share={file.Share.Url}: {ex}");
            ShowNotice("转存播放失败：" + ex.Message, InfoBarSeverity.Error);
            CloudShareFilesStatusText.Text = "转存播放失败：" + ex.Message;
        }
        finally
        {
            CloudShareFilesLoading.Visibility = Visibility.Collapsed;
        }
    }

    private async Task LoadCloudFilesAsync(CloudShare share)
    {
        _cloudFilesCts?.Cancel();
        _cloudFilesCts?.Dispose();
        var cts = new CancellationTokenSource();
        _cloudFilesCts = cts;
        var generation = ++_cloudFilesGeneration;

        CloudShareFilesLoading.Visibility = Visibility.Visible;
        CloudShareFilesPanel.Visibility = Visibility.Collapsed;
        CloudShareFilesRepeater.ItemsSource = null;
        CloudShareFilesStatusText.Text = $"正在解析「{ShortTitle(share.DisplayNote, 30)}」的视频文件…";

        try
        {
            var files = await CloudShareService.ListFilesAsync(share, cts.Token);
            if (generation != _cloudFilesGeneration)
            {
                return;
            }

            CloudShareFilesHeader.Text = $"「{ShortTitle(share.DisplayNote, 46)}」";
            CloudShareFilesSubHeader.Text = files.Count == 0
                ? $"{share.ProviderName} · 没有找到大于 5MB 的视频文件（可能需要提取码、分享已失效或只有小文件）。"
                : share.Provider == "quark"
                    ? $"{share.ProviderName} · {files.Count} 个视频文件（匿名解析；点「转存并播放」会转存后再播放）"
                    : $"{share.ProviderName} · {files.Count} 个视频文件（使用已登录会话解析；点「转存并播放」）";
            CloudShareFilesRepeater.ItemsSource = files;
            CloudShareFilesPanel.Visibility = Visibility.Visible;
        }
        catch (OperationCanceledException)
        {
            if (generation != _cloudFilesGeneration)
            {
                return;
            }
        }
        catch (Exception ex)
        {
            if (generation != _cloudFilesGeneration)
            {
                return;
            }

            App.Log($"Cloud share file list failed provider={share.Provider} share={share.Url}: {ex}");
            CloudShareFilesHeader.Text = "分享文件解析失败";
            CloudShareFilesSubHeader.Text = ex.Message;
            CloudShareFilesPanel.Visibility = Visibility.Visible;
        }
        finally
        {
            if (generation == _cloudFilesGeneration)
            {
                CloudShareFilesLoading.Visibility = Visibility.Collapsed;
            }
        }
    }

    private static string ShortTitle(string text, int maxLength) =>
        text.Length <= maxLength ? text : text[..maxLength] + "…";

    internal IReadOnlyList<string> SourceIdsForSmoke => _sources.Select(source => source.Id).ToList();

    internal bool SourceLoadingForSmoke => _sourceLoading;

    internal string? SourceErrorForSmoke => _sourceError;

    internal int SourceCountForSmoke => _sources.Count;

    internal async Task LoadCloudSharesForSmokeAsync() => await LoadCloudSharesAsync();

    internal int CloudShareCountForSmoke => (CloudShareRepeater.ItemsSource as IEnumerable<CloudShare>)?.Count() ?? 0;

    internal IReadOnlyList<string> CloudShareProvidersForSmoke =>
        (CloudShareRepeater.ItemsSource as IEnumerable<CloudShare>)?.Select(share => share.Provider).Distinct().ToList() ?? [];

    internal async Task<int> LoadFirstCloudShareFilesForSmokeAsync()
    {
        var shares = (CloudShareRepeater.ItemsSource as IEnumerable<CloudShare>)?.ToList() ?? [];
        foreach (var share in shares.OrderBy(item => item.Provider == "quark" ? 0 : 1))
        {
            await LoadCloudFilesAsync(share);
            if (CloudShareFileCountForSmoke > 0)
            {
                return CloudShareFileCountForSmoke;
            }
        }

        // Public search results drift; keep a known-good Quark share as a
        // fallback so a stale search index does not fail the whole smoke.
        await LoadCloudFilesAsync(new CloudShare
        {
            Provider = "quark",
            Url = "https://pan.quark.cn/s/23a0174e7eb9",
            Note = "smoke fallback",
        });
        if (CloudShareFileCountForSmoke > 0)
        {
            return CloudShareFileCountForSmoke;
        }

        return 0;
    }

    internal int CloudShareFileCountForSmoke =>
        (CloudShareFilesRepeater.ItemsSource as IEnumerable<CloudShareFile>)?.Count() ?? 0;

    internal IReadOnlyList<SourceCandidate> SourcesForSmoke => _sources;

    internal string? MediaIdForSmoke => _item?.Id;

    internal string? TitleForSmoke => _item?.Title;

    internal void ScrollToSourcesForSmoke() => PageScroll.ChangeView(null, 420, null, true);

    internal void ScrollToBottomForSmoke() => PageScroll.ChangeView(null, PageScroll.ScrollableHeight, null, true);

    internal void ToggleFavoriteForSmoke() => ToggleFavorite();

    internal void SortBySeedersForSmoke()
    {
        SortCombo.SelectedIndex = 0;
        ApplySort();
        UpdateSourceArea();
    }

    internal void SortByQualityForSmoke()
    {
        SortCombo.SelectedIndex = 1;
        ApplySort();
        UpdateSourceArea();
    }

    internal void PlaySourceForSmoke(string sourceId)
    {
        var source = _allSources.FirstOrDefault(candidate =>
                         candidate.Id.Equals(sourceId, StringComparison.OrdinalIgnoreCase))
                     ?? _sources.FirstOrDefault(candidate =>
                         candidate.Id.Equals(sourceId, StringComparison.OrdinalIgnoreCase));
        if (source is not null)
        {
            PlaySource(source);
        }
    }
}
