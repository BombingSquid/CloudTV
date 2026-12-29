using System.Runtime.InteropServices;
using CloudTv.Desktop.Pages;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Animation;
using Windows.Graphics;
using Windows.UI;

namespace CloudTv.Desktop;

public sealed partial class MainWindow : Window
{
    private sealed record NavVisual(Button Button, FontIcon Icon, TextBlock Label, Border Dot);

    private readonly Dictionary<string, NavVisual> _navVisuals = new();
    private readonly SolidColorBrush _transparent = new(Color.FromArgb(0, 0, 0, 0));
    private string _activeNav = "home";
    private bool _closeStarted;
    private bool _closeAllowed;

    public MainWindow()
    {
        App.Log("MainWindow ctor: before InitializeComponent");
        InitializeComponent();
        App.Log("MainWindow ctor: after InitializeComponent");
        ExtendsContentIntoTitleBar = true;
        SetTitleBar(TitleBarRegion);
        App.Log("MainWindow ctor: titlebar set");

        var hwnd = WinRT.Interop.WindowNative.GetWindowHandle(this);
        var windowId = Microsoft.UI.Win32Interop.GetWindowIdFromWindow(hwnd);
        var appWindow = AppWindow.GetFromWindowId(windowId);
        appWindow.Closing += OnClosing;
        try
        {
            appWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "app.ico"));
        }
        catch
        {
            // The icon is cosmetic; a missing icon must never stop the window.
        }

        appWindow.Title = "CloudTV";
        App.Log("MainWindow ctor: before sizing");
        SizeAndCenter(appWindow, hwnd);
        App.Log("MainWindow ctor: before titlebar colors");
        StyleTitleBar(appWindow);
        App.Log("MainWindow ctor: before nav visuals");

        _navVisuals["home"] = new(NavHome, NavHomeIcon, NavHomeLabel, NavHomeDot);
        _navVisuals["search"] = new(NavSearch, NavSearchIcon, NavSearchLabel, NavSearchDot);
        _navVisuals["favorites"] = new(NavFavorites, NavFavoritesIcon, NavFavoritesLabel, NavFavoritesDot);
        _navVisuals["history"] = new(NavHistory, NavHistoryIcon, NavHistoryLabel, NavHistoryDot);
        _navVisuals["settings"] = new(NavSettings, NavSettingsIcon, NavSettingsLabel, NavSettingsDot);
        UpdateNavVisuals();
        App.Log("MainWindow ctor: done");
    }

    private async void OnClosing(AppWindow sender, AppWindowClosingEventArgs args)
    {
        if (_closeAllowed)
        {
            return;
        }

        args.Cancel = true;
        if (_closeStarted)
        {
            return;
        }

        _closeStarted = true;
        try
        {
            await App.ShutdownAsync();
        }
        catch (Exception ex)
        {
            App.Log("Window close cleanup failed: " + ex.GetType().Name);
        }
        finally
        {
            _closeAllowed = true;
            Close();
        }
    }

    public Frame RootFrameControl => RootFrame;

    private bool _playerFullScreenChrome;

    /// <summary>
    /// Hide the whole app chrome (left sidebar + top title strip) while the
    /// player is in fullscreen so the video can actually cover the screen.
    /// Called from PlayerPage.SetFullScreen and restored when it exits.
    /// </summary>
    public void SetPlayerFullScreenChrome(bool fullScreen)
    {
        if (_playerFullScreenChrome == fullScreen)
        {
            return;
        }

        _playerFullScreenChrome = fullScreen;
        RootGrid.ColumnDefinitions[0].Width = fullScreen ? new GridLength(0) : new GridLength(220);
        SidebarPanel.Visibility = fullScreen ? Visibility.Collapsed : Visibility.Visible;
        TitleBarRegion.Visibility = fullScreen ? Visibility.Collapsed : Visibility.Visible;
        TitleBarRow.Height = fullScreen ? new GridLength(0) : new GridLength(40);
    }

    internal bool PlayerChromeHiddenForSmoke =>
        _playerFullScreenChrome && SidebarPanel.Visibility == Visibility.Collapsed &&
        TitleBarRegion.Visibility == Visibility.Collapsed && TitleBarRow.Height.Value == 0;

    [DllImport("user32.dll")]
    private static extern uint GetDpiForWindow(IntPtr hwnd);

    private static void SizeAndCenter(AppWindow appWindow, IntPtr hwnd)
    {
        var scale = Math.Max(1.0, GetDpiForWindow(hwnd) / 96.0);
        var area = DisplayArea.GetFromWindowId(appWindow.Id, DisplayAreaFallback.Primary).WorkArea;

        var width = Math.Min((int)(1080 * scale), area.Width - (int)(32 * scale));
        var height = Math.Min((int)(700 * scale), area.Height - (int)(32 * scale));
        width = Math.Max(width, 640);
        height = Math.Max(height, 420);

        appWindow.Resize(new SizeInt32(width, height));
        appWindow.Move(new PointInt32(
            area.X + Math.Max(0, (area.Width - width) / 2),
            area.Y + Math.Max(0, (area.Height - height) / 2)));
    }

    private static void StyleTitleBar(AppWindow appWindow)
    {
        var bar = appWindow.TitleBar;
        bar.ButtonBackgroundColor = Color.FromArgb(0, 0, 0, 0);
        bar.ButtonInactiveBackgroundColor = Color.FromArgb(0, 0, 0, 0);
        bar.ButtonForegroundColor = Color.FromArgb(255, 233, 242, 255);
        bar.ButtonInactiveForegroundColor = Color.FromArgb(255, 115, 136, 166);
        bar.ButtonHoverBackgroundColor = Color.FromArgb(255, 24, 42, 66);
        bar.ButtonPressedBackgroundColor = Color.FromArgb(255, 34, 58, 86);
    }

    public void Navigate(string key, object? parameter = null)
    {
        Type? pageType = null;
        string? navKey = null;
        NavigationTransitionInfo transition = new SuppressNavigationTransitionInfo();

        switch (key)
        {
            case "home":
                pageType = typeof(HomePage);
                navKey = "home";
                break;
            case "search":
                pageType = typeof(SearchPage);
                navKey = "search";
                break;
            case "favorites":
                pageType = typeof(FavoritesPage);
                navKey = "favorites";
                break;
            case "history":
                pageType = typeof(HistoryPage);
                navKey = "history";
                break;
            case "settings":
                pageType = typeof(SettingsPage);
                navKey = "settings";
                break;
            case "detail":
                pageType = typeof(DetailPage);
                transition = new EntranceNavigationTransitionInfo();
                break;
            case "player":
                pageType = typeof(PlayerPage);
                break;
        }

        if (pageType is null)
        {
            return;
        }

        if (navKey is not null)
        {
            _activeNav = navKey;
        }

        RootFrame.Navigate(pageType, parameter, transition);
        UpdateNavVisuals();
    }

    public void GoBack(string fallback = "home")
    {
        if (RootFrame.CanGoBack)
        {
            RootFrame.GoBack();
        }
        else
        {
            Navigate(fallback);
        }

    }

    /// <summary>
    /// After "换一个片源" navigates from the player to the detail page, drop
    /// the old PlayerPage entry. Otherwise Back from the new detail page would
    /// land on the old player again and silently restart the previous source.
    /// </summary>
    public void RemovePreviousPlayerFromBackStack()
    {
        var stack = RootFrame.BackStack;
        while (stack.Count > 0 && stack[^1].SourcePageType == typeof(PlayerPage))
        {
            stack.RemoveAt(stack.Count - 1);
        }
    }

    private void Nav_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: string key })
        {
            Navigate(key);
        }
    }

    private void UpdateNavVisuals()
    {
        var accent = (Brush)Application.Current.Resources["AccentBrush"];
        var selected = (Brush)Application.Current.Resources["NavSelectedBrush"];
        var primary = (Brush)Application.Current.Resources["TextPrimaryBrush"];
        var secondary = (Brush)Application.Current.Resources["TextSecondaryBrush"];

        foreach (var (key, visual) in _navVisuals)
        {
            var isActive = key == _activeNav;
            visual.Button.Background = isActive ? selected : _transparent;
            visual.Icon.Foreground = isActive ? accent : secondary;
            visual.Label.Foreground = isActive ? primary : secondary;
            visual.Label.FontWeight = isActive ? Microsoft.UI.Text.FontWeights.SemiBold : Microsoft.UI.Text.FontWeights.Normal;
            visual.Dot.Visibility = isActive ? Visibility.Visible : Visibility.Collapsed;
        }
    }
}
