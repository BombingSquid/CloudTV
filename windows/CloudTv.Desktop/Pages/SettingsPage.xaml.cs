using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;
using CloudTv.Desktop.Services;

namespace CloudTv.Desktop.Pages;

public sealed partial class SettingsPage : Page
{
    private bool _loading;
    private CloudLoginWindow? _loginWindow;

    public SettingsPage()
    {
        InitializeComponent();
    }

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);
        _loading = true;
        var settings = App.Store.State.Settings;
        HardwareSwitch.IsOn = settings.HardwareDecoding;
        AutoAlignSwitch.IsOn = settings.AutoAlignSubtitles;
        AutoPlaySwitch.IsOn = settings.AutoPlay;
        TorrentioSwitch.IsOn = settings.EnableTorrentio;
        KnabenSwitch.IsOn = settings.EnableKnaben;
        QuarkShareSwitch.IsOn = settings.SearchQuarkShares;
        BaiduShareSwitch.IsOn = settings.SearchBaiduShares;
        _loading = false;
        SavedText.Text = "偏好会自动保存在本机。";
        UpdateCloudLoginUi();
        CacheStatusText.Text = string.Empty;
        UpdateCacheSummary();
    }

    private void Setting_Toggled(object sender, RoutedEventArgs e)
    {
        if (_loading || sender is not ToggleSwitch { Tag: string key } toggle)
        {
            return;
        }

        var settings = App.Store.State.Settings;
        switch (key)
        {
            case "hardware":
                settings.HardwareDecoding = toggle.IsOn;
                break;
            case "autoalign":
                settings.AutoAlignSubtitles = toggle.IsOn;
                break;
            case "autoplay":
                settings.AutoPlay = toggle.IsOn;
                break;
            case "torrentio":
                settings.EnableTorrentio = toggle.IsOn;
                break;
            case "knaben":
                settings.EnableKnaben = toggle.IsOn;
                break;
            case "quarkshare":
                settings.SearchQuarkShares = toggle.IsOn;
                break;
            case "baidushare":
                settings.SearchBaiduShares = toggle.IsOn;
                break;
        }

        App.Store.Save();
        SavedText.Text = $"已保存 · {DateTime.Now:HH:mm:ss}";
    }

    internal void ScrollForSmoke(double offset)
    {
        SettingsScroll.ChangeView(null, offset, null, true);
    }

    internal void ToggleHardwareForSmoke() => HardwareSwitch.IsOn = !HardwareSwitch.IsOn;

    internal bool HardwareDecodingForSmoke => App.Store.State.Settings.HardwareDecoding;

    internal void ToggleKnabenForSmoke() => KnabenSwitch.IsOn = !KnabenSwitch.IsOn;

    internal bool KnabenEnabledForSmoke => App.Store.State.Settings.EnableKnaben;

    internal void ToggleQuarkShareForSmoke() => QuarkShareSwitch.IsOn = !QuarkShareSwitch.IsOn;

    internal bool QuarkShareEnabledForSmoke => App.Store.State.Settings.SearchQuarkShares;

    private static readonly string[] CacheFolders = ["torrents", "pansou-cache", ".engine"];

    private static (long Bytes, int Files) GetCacheUsage()
    {
        long bytes = 0;
        var files = 0;
        foreach (var folder in CacheFolders)
        {
            var path = Path.Combine(App.StorageRoot, folder);
            if (!Directory.Exists(path))
            {
                continue;
            }

            try
            {
                foreach (var file in Directory.EnumerateFiles(path, "*", SearchOption.AllDirectories))
                {
                    try
                    {
                        bytes += new FileInfo(file).Length;
                        files++;
                    }
                    catch
                    {
                    }
                }
            }
            catch
            {
            }
        }

        return (bytes, files);
    }

    private static string FormatCacheSize(long bytes) =>
        bytes >= 1024L * 1024 * 1024 ? $"{bytes / 1024d / 1024 / 1024:0.00} GB"
        : bytes >= 1024L * 1024 ? $"{bytes / 1024d / 1024:0.0} MB"
        : bytes >= 1024 ? $"{bytes / 1024d:0.0} KB" : $"{bytes} B";

    private void UpdateCacheSummary()
    {
        var usage = GetCacheUsage();
        CacheSummaryText.Text =
            $"缓存占用 {FormatCacheSize(usage.Bytes)}（{usage.Files} 个文件）：种子缓存、P2P 元数据与 PanSou 缓存。" +
            "不会删除登录会话、收藏、历史和设置。";
    }

    private static int ClearCacheCore()
    {
        var removed = 0;
        foreach (var folder in CacheFolders)
        {
            var path = Path.Combine(App.StorageRoot, folder);
            if (!Directory.Exists(path))
            {
                continue;
            }

            try
            {
                Directory.Delete(path, true);
                removed++;
            }
            catch
            {
                // A playing torrent can hold a file; the next visit can retry.
            }
        }

        return removed;
    }

    private async void ClearCache_Click(object sender, RoutedEventArgs e)
    {
        ClearCacheButton.IsEnabled = false;
        try
        {
            var removed = await Task.Run(ClearCacheCore);
            UpdateCacheSummary();
            CacheStatusText.Text = removed > 0 ? $"已清理 {removed} 个缓存目录" : "没有可清理的缓存";
        }
        catch (Exception ex)
        {
            CacheStatusText.Text = "清理缓存失败：" + ex.Message;
        }
        finally
        {
            ClearCacheButton.IsEnabled = true;
        }
    }

    internal long CacheBytesForSmoke => GetCacheUsage().Bytes;

    internal bool ClearCacheForSmoke()
    {
        var removed = ClearCacheCore();
        UpdateCacheSummary();
        CacheStatusText.Text = removed > 0 ? $"已清理 {removed} 个缓存目录" : "没有可清理的缓存";
        return CacheBytesForSmoke == 0;
    }

    private void UpdateCloudLoginUi()
    {
        var hasQuark = CloudCredentialStore.Get("quark") is not null;
        QuarkSessionText.Text = hasQuark ? "已保存会话" : "未连接";
        QuarkLoginButton.Content = hasQuark ? "重新登录" : "扫码登录";
        QuarkLogoutButton.Visibility = hasQuark ? Visibility.Visible : Visibility.Collapsed;

        var hasBaidu = CloudCredentialStore.Get("baidu") is not null;
        BaiduSessionText.Text = hasBaidu ? "已保存会话" : "未连接";
        BaiduLoginButton.Content = hasBaidu ? "重新登录" : "扫码登录";
        BaiduLogoutButton.Visibility = hasBaidu ? Visibility.Visible : Visibility.Collapsed;
    }

    private void ShowCloudLogin(string provider)
    {
        if (_loginWindow is not null)
        {
            _loginWindow.Activate();
            return;
        }

        var window = new CloudLoginWindow(provider);
        _loginWindow = window;
        window.Closed += (_, _) =>
        {
            _loginWindow = null;
            UpdateCloudLoginUi();
        };
        window.Activate();
    }

    private void QuarkLogin_Click(object sender, RoutedEventArgs e) => ShowCloudLogin("quark");

    private void BaiduLogin_Click(object sender, RoutedEventArgs e) => ShowCloudLogin("baidu");

    private void QuarkLogout_Click(object sender, RoutedEventArgs e)
    {
        CloudCredentialStore.Clear("quark");
        UpdateCloudLoginUi();
    }

    private void BaiduLogout_Click(object sender, RoutedEventArgs e)
    {
        CloudCredentialStore.Clear("baidu");
        UpdateCloudLoginUi();
    }
}
