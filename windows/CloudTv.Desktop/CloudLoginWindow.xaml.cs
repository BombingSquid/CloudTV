using CloudTv.Desktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.Web.WebView2.Core;
using Windows.Graphics;

namespace CloudTv.Desktop;

public sealed partial class CloudLoginWindow : Window
{
    private const string LoginUrl = "https://pan.quark.cn/";
    private readonly CancellationTokenSource _lifetime = new();
    private bool _started;
    private bool _saving;

    public CloudLoginWindow()
    {
        InitializeComponent();
        Title = "CloudTV · 连接夸克网盘";
        HeadingText.Text = "连接夸克网盘";
        InstructionsText.Text = "请在夸克官网扫码登录。确认后，CloudTV 会自动将会话加密保存在当前 Windows 账户下。";
        SaveButton.IsEnabled = false;
        App.Shell.Closed += OwnerClosed;
        Closed += (_, _) =>
        {
            App.Shell.Closed -= OwnerClosed;
            _lifetime.Cancel();
            if (_started) Browser.Close();
            _lifetime.Dispose();
        };

        try
        {
            AppWindow.Resize(new SizeInt32(1024, 740));
        }
        catch
        {
            // Keep the default window size.
        }
    }

    private void OwnerClosed(object sender, WindowEventArgs args) => Close();

    private async void Browser_Loaded(object sender, RoutedEventArgs e)
    {
        if (_started || _lifetime.IsCancellationRequested)
        {
            return;
        }

        _started = true;
        var token = _lifetime.Token;
        try
        {
            StatusText.Text = "正在启动内嵌浏览器…";
            var dataFolder = Path.Combine(App.StorageRoot, "webview2");
            Directory.CreateDirectory(dataFolder);
            var environment = await CoreWebView2Environment.CreateWithOptionsAsync(null, dataFolder, null);
            token.ThrowIfCancellationRequested();
            var options = environment.CreateCoreWebView2ControllerOptions();
            options.IsInPrivateModeEnabled = true;
            await Browser.EnsureCoreWebView2Async(environment, options);
            token.ThrowIfCancellationRequested();
            var core = Browser.CoreWebView2;
            core.NavigationStarting += (_, args) =>
            {
                if (!Uri.TryCreate(args.Uri, UriKind.Absolute, out var uri) || !QuarkHosts.IsLogin(uri))
                {
                    args.Cancel = true;
                }
            };
            core.NewWindowRequested += (_, args) => args.Handled = true;
            core.DownloadStarting += (_, args) => args.Cancel = true;
            core.NavigationCompleted += (_, args) =>
            {
                if (!token.IsCancellationRequested && !args.IsSuccess &&
                    args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                {
                    StatusText.Text = "登录页加载失败，请检查网络后重试。";
                }
            };
            core.Navigate(LoginUrl);
            StatusText.Text = "请使用夸克 App 扫码并确认。";
            SaveButton.IsEnabled = true;
            while (!token.IsCancellationRequested)
            {
                await Task.Delay(1200, token);
                if (await SaveIfLoggedInAsync(token, manual: false))
                {
                    break;
                }
            }
        }
        catch (Exception) when (token.IsCancellationRequested) { }
        catch (Exception ex)
        {
            App.Log("Login window: " + ex.GetType().Name);
            StatusText.Text = "无法打开夸克登录页，请检查 WebView2 运行时和网络连接。";
        }
    }

    private async void Save_Click(object sender, RoutedEventArgs e)
    {
        if (!_lifetime.IsCancellationRequested)
        {
            await SaveIfLoggedInAsync(_lifetime.Token, manual: true);
        }
    }

    private async Task<bool> SaveIfLoggedInAsync(CancellationToken token, bool manual)
    {
        if (_saving || token.IsCancellationRequested)
        {
            return false;
        }

        _saving = true;
        try
        {
            if (Browser.Source?.IdnHost != "pan.quark.cn")
            {
                return false;
            }

            var cookies = await Browser.CoreWebView2.CookieManager.GetCookiesAsync(LoginUrl);
            token.ThrowIfCancellationRequested();
            if (!cookies.Any(cookie => cookie.Name is "__puus" or "__pus" && !string.IsNullOrEmpty(cookie.Value)))
            {
                if (manual)
                {
                    StatusText.Text = "还未完成登录，请先使用夸克 App 扫码并确认。";
                }
                return false;
            }

            var parts = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (var site in new[] { LoginUrl, "https://drive.quark.cn/", "https://drive-pc.quark.cn/" })
            {
                var entries = site == LoginUrl ? cookies : await Browser.CoreWebView2.CookieManager.GetCookiesAsync(site);
                token.ThrowIfCancellationRequested();
                foreach (var entry in entries)
                {
                    if (!string.IsNullOrEmpty(entry.Name) && !string.IsNullOrEmpty(entry.Value))
                    {
                        parts.TryAdd(entry.Name, entry.Value);
                    }
                }
            }

            token.ThrowIfCancellationRequested();
            var session = string.Join("; ", parts.Select(pair => $"{pair.Key}={pair.Value}"));
            StatusText.Text = "正在向夸克确认登录状态…";
            await QuarkAccountService.ConfirmSignInAsync(session, token);
            token.ThrowIfCancellationRequested();
            CloudCredentialStore.Save(session);
            Close();
            return true;
        }
        catch (Exception) when (token.IsCancellationRequested)
        {
            return true;
        }
        catch (Exception ex)
        {
            App.Log("Login save: " + ex.GetType().Name);
            StatusText.Text = "暂时无法确认并保存登录会话。请完成扫码后点击「手动保存并关闭」重试。";
            return true;
        }
        finally
        {
            _saving = false;
        }
    }

    private void Cancel_Click(object sender, RoutedEventArgs e) => Close();
}
