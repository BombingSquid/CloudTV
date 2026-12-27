using Microsoft.UI.Xaml;
using Microsoft.Web.WebView2.Core;
using CloudTv.Desktop.Services;
using Windows.Graphics;

namespace CloudTv.Desktop;

public sealed partial class CloudLoginWindow : Window
{
    private readonly string _provider;
    private bool _webViewReady;
    private bool _loginWatchStarted;
    private bool _saveInFlight;
    private string _loginSignature = string.Empty;
    private CancellationTokenSource? _watchCts;

    public CloudLoginWindow(string provider)
    {
        InitializeComponent();
        _provider = provider;
        var isQuark = provider == "quark";
        Title = isQuark ? "CloudTV · 连接夸克网盘" : "CloudTV · 连接百度网盘";
        HeadingText.Text = isQuark ? "连接夸克网盘" : "连接百度网盘";
        InstructionsText.Text = isQuark
            ? "请在下面的网页中使用夸克 App 扫码登录。登录成功后会自动保存会话并关闭这个窗口；会话 cookie 只保存在本机。"
            : "请在下面的网页中使用百度网盘 App 扫码登录。登录成功后会自动保存会话并关闭这个窗口；会话 cookie 只保存在本机。";
        Closed += (_, _) => _watchCts?.Cancel();
        try
        {
            AppWindow.Resize(new SizeInt32(1500, 1000));
        }
        catch
        {
            // The default window size still works.
        }
    }

    private async void Browser_Loaded(object sender, RoutedEventArgs e)
    {
        if (_webViewReady)
        {
            return;
        }

        _webViewReady = true;
        try
        {
            StatusText.Text = "正在启动内嵌浏览器…";
            var dataFolder = Path.Combine(App.StorageRoot, "webview2");
            Microsoft.Web.WebView2.Core.CoreWebView2Environment environment;
            try
            {
                Directory.CreateDirectory(dataFolder);
                environment = await Microsoft.Web.WebView2.Core.CoreWebView2Environment.CreateWithOptionsAsync(
                    null, dataFolder, null);
            }
            catch (Exception ex) when (ex is UnauthorizedAccessException or IOException)
            {
                dataFolder = Path.Combine(AppContext.BaseDirectory, "webview2-data");
                Directory.CreateDirectory(dataFolder);
                environment = await Microsoft.Web.WebView2.Core.CoreWebView2Environment.CreateWithOptionsAsync(
                    null, dataFolder, null);
            }
            await Browser.EnsureCoreWebView2Async(environment);
            Browser.CoreWebView2.Navigate(_provider == "quark"
                ? "https://pan.quark.cn/"
                : "https://pan.baidu.com/disk/main");
            StatusText.Text = "请在上面的网页里完成登录（可扫码），登录成功后会自动保存并关闭窗口。";
            Browser.CoreWebView2.NavigationCompleted += async (_, args) =>
            {
                if (args.IsSuccess)
                {
                    await Browser.CoreWebView2.ExecuteScriptAsync("document.body.style.zoom='0.6';");
                    StatusText.Text = "请在上面的网页里完成登录（可扫码），登录成功后会自动保存并关闭窗口。";
                    if (!_loginWatchStarted)
                    {
                        _loginWatchStarted = true;
                        var watchTask = WatchForLoginAsync();
                    }
                }
                else if (args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                {
                    StatusText.Text = "登录网页加载失败：" + args.WebErrorStatus;
                }
            };
        }
        catch (Exception ex)
        {
            StatusText.Text = "无法启动内嵌浏览器：" + ex.Message;
        }
    }

    private async void Save_Click(object sender, RoutedEventArgs e) => await SaveAndCloseAsync();

    private async Task WatchForLoginAsync()
    {
        _watchCts?.Cancel();
        _watchCts = new CancellationTokenSource();
        var token = _watchCts.Token;
        try
        {
            // Let the page settle and remember its pre-login cookie state.
            await Task.Delay(1800, token);
            _loginSignature = await GetLoginSignatureAsync();
            while (!token.IsCancellationRequested)
            {
                await Task.Delay(1200, token);
                var signature = await GetLoginSignatureAsync();
                var url = Browser.Source?.AbsoluteUri ?? string.Empty;
                var onDrivePage = url.Contains("/disk", StringComparison.OrdinalIgnoreCase) ||
                                  url.Contains("/main", StringComparison.OrdinalIgnoreCase);
                // Baidu sets BDUSS on passport.baidu.com before the sign-in is
                // finished; saving at that point gives an invalid session. Wait
                // until the page actually lands on pan.baidu.com/disk/main.
                var loginComplete = _provider == "baidu"
                    ? onDrivePage && (Browser.Source?.Host ?? string.Empty).EndsWith("pan.baidu.com", StringComparison.OrdinalIgnoreCase)
                    : signature.Length > 0 && (signature != _loginSignature || onDrivePage);
                if (loginComplete)
                {
                    StatusText.Text = "检测到登录成功，正在保存会话…";
                    await Task.Delay(800, token);
                    await SaveAndCloseAsync();
                    break;
                }
            }
        }
        catch (OperationCanceledException)
        {
        }
        catch (Exception ex)
        {
            StatusText.Text = "等待登录状态失败：" + ex.Message;
        }
    }

    private async Task<string> GetLoginSignatureAsync()
    {
        try
        {
            var cookies = await Browser.CoreWebView2.CookieManager.GetCookiesAsync(
                _provider == "quark" ? "https://pan.quark.cn/" : "https://pan.baidu.com/");
            for (var index = 0; index < cookies.Count; index++)
            {
                var cookie = cookies[index];
                var isLoginCookie = _provider == "quark"
                    ? cookie.Name is "__puus" or "__pus"
                    : cookie.Name.StartsWith("BDUSS", StringComparison.OrdinalIgnoreCase);
                if (isLoginCookie && !string.IsNullOrEmpty(cookie.Value))
                {
                    return cookie.Name + "=" + cookie.Value;
                }
            }
        }
        catch
        {
            // The page may still be navigating.
        }

        return string.Empty;
    }

    private async Task SaveAndCloseAsync()
    {
        if (_saveInFlight)
        {
            return;
        }

        if (!_webViewReady)
        {
            StatusText.Text = "登录网页还没加载好，请稍等一会儿。";
            return;
        }

        _saveInFlight = true;
        SaveButton.IsEnabled = false;
        StatusText.Text = "正在读取登录会话…";
        try
        {
            var cookie = await CollectCookiesAsync();
            if (string.IsNullOrWhiteSpace(cookie))
            {
                StatusText.Text = "没有发现登录 cookie。请先在网页里登录，再点保存。";
                _saveInFlight = false;
                SaveButton.IsEnabled = true;
                return;
            }

            CloudCredentialStore.Save(_provider, cookie);
            StatusText.Text = "登录会话已保存到本机。可以关闭这个窗口了。";
            await Task.Delay(500);
            Close();
        }
        catch (Exception ex)
        {
            StatusText.Text = "保存登录会话失败：" + ex.Message;
            _saveInFlight = false;
        }
        finally
        {
            SaveButton.IsEnabled = true;
        }
    }

    private async Task<string> CollectCookiesAsync()
    {
        var urls = _provider == "quark"
            ? new[] { "https://pan.quark.cn/", "https://drive.quark.cn/", "https://drive-pc.quark.cn/" }
            : new[] { "https://pan.baidu.com/" };
        var parts = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var url in urls)
        {
            var cookies = await Browser.CoreWebView2.CookieManager.GetCookiesAsync(url);
            for (var index = 0; index < cookies.Count; index++)
            {
                var cookie = cookies[index];
                if (string.IsNullOrEmpty(cookie.Name))
                {
                    continue;
                }

                var pair = cookie.Name + "=" + cookie.Value;
                if (seen.Add(pair))
                {
                    parts.Add(pair);
                }
            }
        }

        return string.Join("; ", parts);
    }

    private void Cancel_Click(object sender, RoutedEventArgs e) => Close();
}
