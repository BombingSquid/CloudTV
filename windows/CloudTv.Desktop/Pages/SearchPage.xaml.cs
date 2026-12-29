using CloudTv.Desktop.Models;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Navigation;
using Windows.UI;

namespace CloudTv.Desktop.Pages;

public sealed partial class SearchPage : Page
{
    private static readonly string[] Genres =
    [
        "动作", "动画", "冒险", "剧情", "喜剧", "奇幻", "家庭", "恐怖", "悬疑",
        "爱情", "科幻", "犯罪", "惊悚", "战争", "历史", "音乐", "纪录", "西部",
    ];

    private string _kind = "all";
    private string _genre = string.Empty;
    private int _year;
    private string _sort = "热门";
    private bool _filtersInitialized;
    private bool _initializingFilters;
    private CancellationTokenSource? _onlineCts;
    private IReadOnlyList<MediaItem> _onlineItems = [];
    private bool _onlineLoading;
    private string? _onlineError;
    private int _onlineGeneration;

    public SearchPage()
    {
        InitializeComponent();
    }

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);
        EnsureFiltersInitialized();
        if (e.Parameter is SearchRequest request)
        {
            if (request.Kind is "movie" or "series")
            {
                _kind = request.Kind;
            }

            if (!string.IsNullOrWhiteSpace(request.Genre))
            {
                _genre = request.Genre;
            }

            if (request.Year is > 0)
            {
                _year = request.Year.Value;
            }

            if (!string.IsNullOrWhiteSpace(request.Sort))
            {
                _sort = request.Sort;
            }

            if (!string.IsNullOrWhiteSpace(request.Query))
            {
                SearchBox.Text = request.Query;
            }
        }

        SyncFilterSelection();
        UpdateFilterVisuals();
        ScheduleOnlineSearch();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        base.OnNavigatedFrom(e);
        _onlineGeneration++;
        _onlineCts?.Cancel();
        _onlineCts?.Dispose();
        _onlineCts = null;
    }

    private void EnsureFiltersInitialized()
    {
        if (_filtersInitialized)
        {
            return;
        }

        _filtersInitialized = true;
        _initializingFilters = true;
        try
        {
            GenreFilter.Items.Add(new ComboBoxItem { Content = "全部题材", Tag = string.Empty });
            foreach (var genre in Genres)
            {
                GenreFilter.Items.Add(new ComboBoxItem { Content = genre, Tag = genre });
            }

            YearFilter.Items.Add(new ComboBoxItem { Content = "全部年份", Tag = string.Empty });
            for (var year = 2026; year >= 2006; year--)
            {
                YearFilter.Items.Add(new ComboBoxItem { Content = year.ToString(), Tag = year.ToString() });
            }

            foreach (var sort in new[] { "热门", "本周趋势", "今日趋势", "最新上线" })
            {
                SortFilter.Items.Add(new ComboBoxItem { Content = sort, Tag = sort });
            }

            GenreFilter.SelectedIndex = 0;
            YearFilter.SelectedIndex = 0;
            SortFilter.SelectedIndex = 0;
        }
        finally
        {
            _initializingFilters = false;
        }
    }

    private void SyncFilterSelection()
    {
        _initializingFilters = true;
        try
        {
            SelectByTag(GenreFilter, _genre);
            SelectByTag(YearFilter, _year > 0 ? _year.ToString() : string.Empty);
            SelectByTag(SortFilter, _sort);
        }
        finally
        {
            _initializingFilters = false;
        }
    }

    private static void SelectByTag(ComboBox combo, string tag)
    {
        for (var i = 0; i < combo.Items.Count; i++)
        {
            if (combo.Items[i] is ComboBoxItem { Tag: string value } && value == tag)
            {
                combo.SelectedIndex = i;
                return;
            }
        }

        combo.SelectedIndex = 0;
    }

    private void SearchBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        ClearButton.Visibility = string.IsNullOrEmpty(SearchBox.Text) ? Visibility.Collapsed : Visibility.Visible;
        ScheduleOnlineSearch();
    }

    private void ClearButton_Click(object sender, RoutedEventArgs e)
    {
        SearchBox.Text = string.Empty;
        SearchBox.Focus(FocusState.Programmatic);
    }

    private void QuickSearch_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: string query })
        {
            SearchBox.Text = query;
            SearchBox.SelectionStart = SearchBox.Text.Length;
        }
    }

    private void Filter_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: string kind })
        {
            _kind = kind;
            UpdateFilterVisuals();
            ScheduleOnlineSearch();
        }
    }

    private void BrowseFilter_SelectionChanged(object sender, SelectionChangedEventArgs e)
    {
        if (_initializingFilters || !_filtersInitialized)
        {
            return;
        }

        _genre = GenreFilter.SelectedItem is ComboBoxItem { Tag: string genre } ? genre : string.Empty;
        _year = YearFilter.SelectedItem is ComboBoxItem { Tag: string year } &&
                int.TryParse(year, out var parsedYear)
            ? parsedYear
            : 0;
        _sort = SortFilter.SelectedItem is ComboBoxItem { Tag: string sort } && sort.Length > 0
            ? sort
            : "热门";
        ScheduleOnlineSearch();
    }

    private void ClearBrowseFilters_Click(object sender, RoutedEventArgs e)
    {
        _genre = string.Empty;
        _year = 0;
        _sort = "热门";
        SyncFilterSelection();
        ScheduleOnlineSearch();
    }

    private void Reset_Click(object sender, RoutedEventArgs e)
    {
        _kind = "all";
        _genre = string.Empty;
        _year = 0;
        _sort = "热门";
        _initializingFilters = true;
        try
        {
            SearchBox.Text = string.Empty;
        }
        finally
        {
            _initializingFilters = false;
        }

        SyncFilterSelection();
        UpdateFilterVisuals();
        ScheduleOnlineSearch();
    }

    // ---------------------------------------------------- live TMDB browse / search

    private void ScheduleOnlineSearch()
    {
        _onlineGeneration++;
        _onlineCts?.Cancel();
        _onlineCts?.Dispose();
        _onlineCts = new CancellationTokenSource();
        var token = _onlineCts.Token;
        var generation = _onlineGeneration;
        var query = (SearchBox.Text ?? string.Empty).Trim();
        _onlineItems = [];
        _onlineLoading = true;
        _onlineError = null;
        UpdateOnlineUi();
        UpdateEmptyState();

        if (query.Length == 0)
        {
            _ = LoadBrowseAsync(generation, token);
        }
        else
        {
            _ = SearchOnlineAsync(query, _kind == "all" ? null : _kind, generation, token);
        }
    }

    private async Task LoadBrowseAsync(int generation, CancellationToken token)
    {
        try
        {
            await Task.Delay(120, token);
            var kinds = _kind == "all" ? new[] { "movie", "series" } : new[] { _kind };
            var results = new List<MediaItem>();
            foreach (var kind in kinds)
            {
                var (catalogId, extra) = BuildBrowseRequest(kind);
                results.AddRange(await App.Online.GetCatalogPageAsync(kind, catalogId, extra, token));
            }

            results = FilterResults(results, _year, _genre);
            if (generation != _onlineGeneration || token.IsCancellationRequested)
            {
                return;
            }

            _onlineItems = results;
            _onlineLoading = false;
            _onlineError = null;
        }
        catch (OperationCanceledException)
        {
            return;
        }
        catch (Exception ex)
        {
            if (generation != _onlineGeneration)
            {
                return;
            }

            _onlineItems = [];
            _onlineLoading = false;
            _onlineError = "TMDB 实时片库暂时不可用：" + ex.Message;
        }

        if (generation == _onlineGeneration)
        {
            UpdateOnlineUi();
            UpdateEmptyState();
        }
    }

    private (string CatalogId, string? Extra) BuildBrowseRequest(string kind)
    {
        if (_year > 0)
        {
            return ("tmdb.year", "genre=" + _year);
        }

        if (_sort == "最新上线")
        {
            var genreExtra = GenreExtra(kind);
            return ("tmdb.latest", genreExtra);
        }

        if (_sort == "本周趋势")
        {
            return ("tmdb.trending", "genre=Week");
        }

        if (_sort == "今日趋势")
        {
            return ("tmdb.trending", "genre=Day");
        }

        return ("tmdb.top", GenreExtra(kind));
    }

    private string? GenreExtra(string kind)
    {
        if (_genre.Length == 0)
        {
            return null;
        }

        var genre = kind == "series" ? SeriesGenre(_genre) : _genre;
        return genre is null ? null : "genre=" + Uri.EscapeDataString(genre);
    }

    private static string? SeriesGenre(string genre) => genre switch
    {
        "动作" or "冒险" => "动作冒险",
        "科幻" or "奇幻" => "Sci-Fi & Fantasy",
        "战争" or "历史" => "War & Politics",
        "纪录" => "纪录",
        "儿童" => "儿童",
        "新闻" => "新闻",
        "真人秀" => "真人秀",
        "肥皂剧" => "肥皂剧",
        "脱口秀" => "脱口秀",
        "动画" => "动画",
        "喜剧" => "喜剧",
        "剧情" => "剧情",
        "家庭" => "家庭",
        "悬疑" => "悬疑",
        "犯罪" => "犯罪",
        "西部" => "西部",
        _ => null,
    };

    private static bool MatchesGenre(MediaItem item, string genre)
    {
        var aliases = genre switch
        {
            "动作" => new[] { "动作", "动作冒险" },
            "冒险" => new[] { "冒险", "动作冒险" },
            "科幻" => new[] { "科幻", "Sci-Fi & Fantasy" },
            "奇幻" => new[] { "奇幻", "Sci-Fi & Fantasy" },
            "战争" => new[] { "战争", "War & Politics" },
            "历史" => new[] { "历史", "War & Politics" },
            _ => new[] { genre },
        };
        return item.Genres.Any(value => aliases.Any(alias =>
            string.Equals(alias, value, StringComparison.OrdinalIgnoreCase)));
    }

    private static List<MediaItem> FilterResults(IEnumerable<MediaItem> items, int year, string genre)
    {
        var result = items.Where(item => year == 0 || item.Year == year)
            .Where(item => genre.Length == 0 || MatchesGenre(item, genre))
            .GroupBy(item => item.Id, StringComparer.OrdinalIgnoreCase)
            .Select(group => group.First())
            .ToList();
        return result;
    }

    private async Task SearchOnlineAsync(string query, string? kind, int generation, CancellationToken token)
    {
        try
        {
            await Task.Delay(350, token);
            var results = await App.Online.SearchAsync(query, kind, token);
            results = FilterResults(results, _year, _genre);
            if (generation != _onlineGeneration || token.IsCancellationRequested)
            {
                return;
            }

            _onlineItems = results;
            _onlineLoading = false;
            _onlineError = null;
        }
        catch (OperationCanceledException)
        {
            return;
        }
        catch (Exception ex)
        {
            if (generation != _onlineGeneration)
            {
                return;
            }

            _onlineItems = [];
            _onlineLoading = false;
            _onlineError = "在线搜索暂时不可用：" + ex.Message;
        }

        if (generation == _onlineGeneration)
        {
            UpdateOnlineUi();
            UpdateEmptyState();
        }
    }

    private void UpdateOnlineUi()
    {
        var hasQuery = !string.IsNullOrWhiteSpace(SearchBox.Text);
        OnlineSection.Visibility = Visibility.Visible;
        OnlineSectionTitle.Text = hasQuery ? "在线搜索" : "TMDB 实时片库";
        OnlineRepeater.ItemsSource = _onlineItems;
        OnlineLoading.Visibility = _onlineLoading ? Visibility.Visible : Visibility.Collapsed;
        OnlineStatusText.Text = hasQuery ? "正在搜索在线片库…" : "正在加载 TMDB 实时片库…";
        OnlineErrorText.Visibility = _onlineError is null ? Visibility.Collapsed : Visibility.Visible;
        OnlineErrorText.Text = _onlineError ?? string.Empty;
        OnlineCountText.Text = _onlineLoading || _onlineError is not null
            ? string.Empty
            : $"{_onlineItems.Count} 部";
        ResultSummary.Text = _onlineLoading ? "正在加载 TMDB…" : $"TMDB 实时 · {_onlineItems.Count} 部";
    }

    private void UpdateEmptyState()
    {
        var hasQuery = !string.IsNullOrWhiteSpace(SearchBox.Text);
        var showEmpty = !_onlineLoading && _onlineItems.Count == 0 && _onlineError is null;
        EmptyPanel.Visibility = showEmpty ? Visibility.Visible : Visibility.Collapsed;
        EmptyHint.Text = hasQuery
            ? $"没有找到“{SearchBox.Text.Trim()}”匹配的在线作品，换个关键词或清除筛选试试。"
            : "当前筛选条件没有匹配的 TMDB 作品，换个题材 / 年份 / 榜单试试。";
    }

    private void UpdateFilterVisuals()
    {
        SetFilterState(FilterAll, _kind == "all");
        SetFilterState(FilterMovie, _kind == "movie");
        SetFilterState(FilterSeries, _kind == "series");
    }

    private static void SetFilterState(Button button, bool selected)
    {
        var accent = (Brush)Application.Current.Resources["AccentBrush"];
        var secondary = (Brush)Application.Current.Resources["TextSecondaryBrush"];
        var accentSoft = (Brush)Application.Current.Resources["AccentSoftBrush"];

        button.Background = selected ? accentSoft : new SolidColorBrush(Color.FromArgb(0, 0, 0, 0));
        button.Foreground = selected ? accent : secondary;
        button.BorderBrush = selected
            ? accent
            : new SolidColorBrush(Color.FromArgb(255, 38, 57, 84));
        button.FontWeight = selected
            ? Microsoft.UI.Text.FontWeights.SemiBold
            : Microsoft.UI.Text.FontWeights.Normal;
    }

    internal void SetQueryForSmoke(string query)
    {
        SearchBox.Text = query;
    }

    internal bool IsOnlineLoadingForSmoke => _onlineLoading;

    internal int OnlineResultCountForSmoke => _onlineItems.Count;

    internal IReadOnlyList<MediaItem> OnlineItemsForSmoke => _onlineItems;

    internal void SetFilterForSmoke(string? genre, int year)
    {
        _genre = genre ?? string.Empty;
        _year = year;
        SyncFilterSelection();
        ScheduleOnlineSearch();
    }
}
