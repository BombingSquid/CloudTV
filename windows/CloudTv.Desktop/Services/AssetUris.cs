using Microsoft.UI.Xaml.Media.Imaging;

namespace CloudTv.Desktop.Services;

internal static class AssetUris
{
    public static Uri For(string relativePath) =>
        new(Path.Combine(AppContext.BaseDirectory, relativePath.Replace('/', Path.DirectorySeparatorChar)));

    public static BitmapImage Image(string relativePath) => new(For(relativePath));
}
