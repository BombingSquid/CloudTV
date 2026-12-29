using CloudTv.Desktop.Models;
using CloudTv.Desktop.Services;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;

namespace CloudTv.Desktop.Pages;

public sealed partial class HistoryPage : Page
{
    public HistoryPage()
    {
        InitializeComponent();
    }

    private CancellationTokenSource? _lifetime;

    protected override async void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);
        _lifetime = new CancellationTokenSource();
        await RefreshAsync();
    }

    protected override void OnNavigatedFrom(NavigationEventArgs e)
    {
        _lifetime?.Cancel();
        _lifetime?.Dispose();
        _lifetime = null;
        base.OnNavigatedFrom(e);
    }

    private async Task RefreshAsync()
    {
        var token = _lifetime?.Token ?? new CancellationToken(canceled: true);
        var entries = new List<HistoryEntry>();
        foreach (var record in App.Store.State.History.ToList())
        {
            if (token.IsCancellationRequested) return;
            var media = App.Online.Find(record.MediaId);
            if (media is null)
            {
                try
                {
                    media = await App.Online.GetDetailsAsync(record.MediaId, token);
                }
                catch
                {
                    // Offline: keep going with the other entries.
                }
            }

            if (media is not null)
            {
                entries.Add(new HistoryEntry { Media = media, Record = record });
            }
        }

        if (token.IsCancellationRequested) return;
        HistoryRepeater.ItemsSource = entries;
        EmptyPanel.Visibility = entries.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        ClearButton.Visibility = entries.Count == 0 ? Visibility.Collapsed : Visibility.Visible;
        SubtitleText.Text = entries.Count == 0
            ? "看过的影片会出现在这里，方便接着看。"
            : $"共 {entries.Count} 条观看记录 · 最近观看在前";
    }

    private async void Resume_Click(object sender, RoutedEventArgs e)
    {
        if (sender is not FrameworkElement { Tag: HistoryEntry entry })
        {
            return;
        }

        if (CloudPlaybackResolver.CanResume(entry.Record))
        {
            var token = _lifetime?.Token ?? new CancellationToken(canceled: true);
            var button = sender as Control;
            if (button is not null)
            {
                button.IsEnabled = false;
            }

            var oldSubtitle = SubtitleText.Text;
            SubtitleText.Text = $"正在准备「{entry.Media.Title}」的网盘续播，无需重新搜索…";
            try
            {
                var request = await CloudPlaybackResolver.CreateResumeRequestAsync(entry.Media, entry.Record, token);
                token.ThrowIfCancellationRequested();
                if (request is not null)
                {
                    SubtitleText.Text = oldSubtitle;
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
                SubtitleText.Text = oldSubtitle;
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

            SubtitleText.Text = oldSubtitle;
        }

        App.Shell.Navigate("detail", entry.Media.Id);
    }

    private async void DeleteEntry_Click(object sender, RoutedEventArgs e)
    {
        if (sender is FrameworkElement { Tag: HistoryEntry entry } &&
            App.Store.RemoveHistory(entry.Record))
        {
            await RefreshAsync();
        }
    }

    private async void ClearButton_Click(object sender, RoutedEventArgs e)
    {
        if (App.Store.State.History.Count == 0)
        {
            return;
        }

        var dialog = new ContentDialog
        {
            XamlRoot = XamlRoot,
            Title = "清空观看历史？",
            Content = "这会删除本机保存的全部观看记录，不会影响收藏和片源选择。",
            PrimaryButtonText = "清空",
            CloseButtonText = "取消",
            DefaultButton = ContentDialogButton.Close,
        };
        var result = await dialog.ShowAsync();
        if (result == ContentDialogResult.Primary)
        {
            App.Store.ClearHistory();
            await RefreshAsync();
        }
    }

    private void Discover_Click(object sender, RoutedEventArgs e) => App.Shell.Navigate("home");
}
