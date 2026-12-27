using CloudTv.Desktop.Models;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Navigation;

namespace CloudTv.Desktop.Pages;

public sealed partial class FavoritesPage : Page
{
    public FavoritesPage()
    {
        InitializeComponent();
    }

    protected override void OnNavigatedTo(NavigationEventArgs e)
    {
        base.OnNavigatedTo(e);
        var favorites = App.Store.State.Favorites
            .Select(id => App.Catalog.Find(id))
            .OfType<MediaItem>()
            .ToList();

        FavoritesRepeater.ItemsSource = favorites;
        EmptyPanel.Visibility = favorites.Count == 0 ? Visibility.Visible : Visibility.Collapsed;
        SubtitleText.Text = favorites.Count == 0
            ? "把想看的留在这里，随时回来看。"
            : $"共 {favorites.Count} 部作品 · 最近收藏在前";
    }

    private void Discover_Click(object sender, RoutedEventArgs e) => App.Shell.Navigate("home");
}
