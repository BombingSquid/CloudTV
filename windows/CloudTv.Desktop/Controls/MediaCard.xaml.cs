using CloudTv.Desktop.Models;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace CloudTv.Desktop.Controls;

public sealed partial class MediaCard : UserControl
{
    public static readonly DependencyProperty ItemProperty = DependencyProperty.Register(
        nameof(Item),
        typeof(MediaItem),
        typeof(MediaCard),
        new PropertyMetadata(null));

    public MediaCard()
    {
        InitializeComponent();
    }

    public MediaItem? Item
    {
        get => (MediaItem?)GetValue(ItemProperty);
        set => SetValue(ItemProperty, value);
    }

    private void OnClick(object sender, RoutedEventArgs e)
    {
        if (Item is not null)
        {
            App.Shell.Navigate("detail", Item.Id);
        }
    }
}
