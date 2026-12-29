using CloudTv.Desktop.Models;
using CloudTv.Desktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;
using Windows.UI;

namespace CloudTv.Desktop.Pages;

public sealed partial class HomePage : Page
{
    private IReadOnlyList<MediaItem> _heroes = [];
    private int _heroIndex;
    private CancellationTokenSource? _discoverCts;

    public HomePage()
    {
        InitializeComponent();
    }

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);

        _heroes = [];
        _heroIndex = 0;
        MoviesRepeater.ItemsSource = Array.Empty<MediaItem>();
        SeriesRepeater.ItemsSource = Array.Empty<MediaItem>();
        DiscoverSubtitleText.Text = "正在加载 TMDB 实时片单…";
        RefreshPersonalRows();
        _discoverCts?.Cancel();
        _discoverCts?.Dispose();
        _discoverCts = new CancellationTokenSource();
        _ = LoadDiscoverAsync(_discoverCts.Token);
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        base.OnNavigatedFrom(e);
        _discoverCts?.Cancel();
        _discoverCts?.Dispose();
        _discoverCts = null;
    }

    private async Task LoadDiscoverAsync(CancellationToken token)
    {
        try
        {
            var movieTask = App.Online.GetCatalogPageAsync("movie", "tmdb.top", null, token);
            var seriesTask = App.Online.GetCatalogPageAsync("series", "tmdb.top", null, token);
            await Task.WhenAll(movieTask, seriesTask);
            if (token.IsCancellationRequested)
            {
                return;
            }

            var movies = movieTask.Result;
            var series = seriesTask.Result;
            MoviesRepeater.ItemsSource = movies;
            SeriesRepeater.ItemsSource = series;
            _heroes = movies.Where(item => !string.IsNullOrWhiteSpace(item.BackdropUrl)).Take(4)
                .Concat(series.Where(item => !string.IsNullOrWhiteSpace(item.BackdropUrl)).Take(2))
                .GroupBy(item => item.Id, StringComparer.OrdinalIgnoreCase)
                .Select(group => group.First())
                .ToList();
            _heroIndex = 0;
            ShowHero();
            DiscoverSubtitleText.Text = "TMDB 实时片单 · 热门电影 / 热门剧集";
        }
        catch (OperationCanceledException)
        {
        }
        catch (Exception ex)
        {
            DiscoverSubtitleText.Text = "TMDB 实时片单加载失败：" + ex.Message;
            if (_heroes.Count == 0)
            {
                HeroKicker.Text = "TMDB 加载失败";
                HeroTitle.Text = "暂时没有实时片单";
                HeroMeta.Text = "可以打开搜索页重试，或检查网络后再回来。";
                HeroOverview.Text = string.Empty;
                HeroRating.Text = string.Empty;
            }
        }
    }

    private void RefreshPersonalRows()
    {
        var recent = new List<HistoryEntry>();
        foreach (var record in App.Store.State.History)
        {
            var media = App.Online.Find(record.MediaId);
            if (media is null)
            {
                continue;
            }

            recent.Add(new HistoryEntry { Media = media, Record = record });
            if (recent.Count >= 8)
            {
                break;
            }
        }

        ContinueRepeater.ItemsSource = recent;
        ContinueSection.Visibility = recent.Count > 0 ? Visibility.Visible : Visibility.Collapsed;

        var favorites = App.Store.State.Favorites
            .Select(id => App.Online.Find(id))
            .OfType<MediaItem>()
            .ToList();
        FavoritesRepeater.ItemsSource = favorites;
        FavoriteSection.Visibility = favorites.Count > 0 ? Visibility.Visible : Visibility.Collapsed;
    }

    private async void ContinueEntry_Click(object sender, RoutedEventArgs e)
    {
        if (sender is not FrameworkElement { Tag: HistoryEntry entry })
        {
            return;
        }

        if (CloudPlaybackResolver.CanResume(entry.Record))
        {
            var token = _discoverCts?.Token ?? new CancellationToken(canceled: true);
            var button = sender as Control;
            if (button is not null)
            {
                button.IsEnabled = false;
            }

            try
            {
                var request = await CloudPlaybackResolver.CreateResumeRequestAsync(entry.Media, entry.Record, token);
                token.ThrowIfCancellationRequested();
                if (request is not null)
                {
                    App.Shell.Navigate("player", request);
                    return;
                }
            }
            catch (Exception) when (token.IsCancellationRequested)
            {
                return;
            }
            catch (Exception ex)
            {
                App.Log($"Cloud history resume failed: {ex.GetType().Name}");
                if (button is not null)
                {
                    button.IsEnabled = true;
                }

                var dialog = new ContentDialog
                {
                    XamlRoot = XamlRoot,
                    Title = "网盘续播失败",
                    Content = ex.Message + "\n\n可以回详情页重新选一个片源。",
                    PrimaryButtonText = "去详情页",
                    CloseButtonText = "取消",
                    DefaultButton = ContentDialogButton.Close,
                };
                if (await dialog.ShowAsync() == ContentDialogResult.Primary && !token.IsCancellationRequested)
                {
                    App.Shell.Navigate("detail", entry.Media.Id);
                }

                return;
            }
            finally
            {
                if (button is not null)
                {
                    button.IsEnabled = true;
                }
            }
        }

        App.Shell.Navigate("detail", entry.Media.Id);
    }

    private void ShowHero()
    {
        if (_heroes.Count == 0)
        {
            return;
        }

        var item = _heroes[_heroIndex];
        HeroImage.Source = item.BackdropImage;
        HeroKicker.Text = $"TMDB 实时热门 · {item.KindLabel}";
        HeroTitle.Text = item.Title;
        HeroMeta.Text = $"{item.OriginalTitle}  ·  {item.MetaLine}";
        HeroOverview.Text = item.Overview;
        HeroRating.Text = item.RatingText;
        RebuildHeroDots();
    }

    private void RebuildHeroDots()
    {
        HeroDots.Children.Clear();
        var accent = (Brush)Application.Current.Resources["AccentBrush"];

        for (var i = 0; i < _heroes.Count; i++)
        {
            var isActive = i == _heroIndex;
            var pip = new Border
            {
                Width = isActive ? 22 : 7,
                Height = 7,
                CornerRadius = new CornerRadius(4),
                Background = isActive
                    ? accent
                    : new SolidColorBrush(Color.FromArgb(120, 255, 255, 255)),
            };
            var dot = new Button
            {
                Content = pip,
                Tag = i,
                Padding = new Thickness(0),
                Style = (Style)Application.Current.Resources["CardButtonStyle"],
            };
            AutomationProperties.SetName(dot, $"精选 {i + 1}");
            dot.Click += HeroDot_Click;
            HeroDots.Children.Add(dot);
        }
    }

    private void HeroDot_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: int index } && index >= 0 && index < _heroes.Count)
        {
            _heroIndex = index;
            ShowHero();
        }
    }

    private void HeroDetail_Click(object sender, RoutedEventArgs e)
    {
        if (_heroes.Count > 0)
        {
            App.Shell.Navigate("detail", _heroes[_heroIndex].Id);
        }
    }

    private void HeroShuffle_Click(object sender, RoutedEventArgs e)
    {
        if (_heroes.Count == 0)
        {
            return;
        }

        _heroIndex = (_heroIndex + 1) % _heroes.Count;
        ShowHero();
    }

    private void GoSearch_Click(object sender, RoutedEventArgs e) => App.Shell.Navigate("search");

    private void ViewAllMovies_Click(object sender, RoutedEventArgs e) =>
        App.Shell.Navigate("search", new SearchRequest(Kind: "movie"));

    private void ViewAllSeries_Click(object sender, RoutedEventArgs e) =>
        App.Shell.Navigate("search", new SearchRequest(Kind: "series"));

    internal void ScrollForSmoke(double offset) => PageScroll.ChangeView(null, offset, null, true);

    internal int DiscoverMovieCountForSmoke =>
        (MoviesRepeater.ItemsSource as IEnumerable<MediaItem>)?.Count() ?? 0;

    internal int DiscoverSeriesCountForSmoke =>
        (SeriesRepeater.ItemsSource as IEnumerable<MediaItem>)?.Count() ?? 0;

    internal IReadOnlyList<MediaItem> DiscoverMoviesForSmoke =>
        (MoviesRepeater.ItemsSource as IEnumerable<MediaItem>)?.ToList() ?? [];
}
