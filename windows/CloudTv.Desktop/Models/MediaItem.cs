using System.Globalization;
using System.Text.Json.Serialization;
using CloudTv.Desktop.Services;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;

namespace CloudTv.Desktop.Models;

public sealed class MediaItem
{
    public string Id { get; set; } = string.Empty;
    public string ImdbId { get; set; } = string.Empty;
    public string Title { get; set; } = string.Empty;
    public string OriginalTitle { get; set; } = string.Empty;
    public int Year { get; set; }
    public string Kind { get; set; } = "movie";
    public double Rating { get; set; }
    public string Runtime { get; set; } = string.Empty;
    public List<string> Genres { get; set; } = [];
    public string Overview { get; set; } = string.Empty;
    public List<string> Cast { get; set; } = [];
    public string Accent { get; set; } = "#7DCCFF";
    public bool Featured { get; set; }
    public string Highlight { get; set; } = string.Empty;
    public int SeasonCount { get; set; }
    public List<string> Directors { get; set; } = [];

    // Online items (resolved from the TMDB zh + Cinemeta addons) use remote art
    // and are cached in App's online-cache.json. Curated items leave these empty.
    public string PosterUrl { get; set; } = string.Empty;
    public string BackdropUrl { get; set; } = string.Empty;
    public int TmdbId { get; set; }
    public bool IsOnline { get; set; }

    [JsonIgnore] public bool IsSeries => Kind == "series";
    [JsonIgnore] public string KindLabel => IsSeries ? "剧集" : "电影";
    [JsonIgnore] public string RatingText => Rating > 0 ? Rating.ToString("0.0", CultureInfo.InvariantCulture) : "暂无";
    [JsonIgnore] public string GenreLine => string.Join(" / ", Genres);
    [JsonIgnore] public string CardMeta => $"{Year} · {GenreLine}";
    [JsonIgnore] public string MetaLine => $"{Year} · {KindLabel} · {Runtime} · {GenreLine}";
    [JsonIgnore] public string CastLine => string.Join(" / ", Cast);
    [JsonIgnore] public string SearchText =>
        $"{Title} {OriginalTitle} {KindLabel} {GenreLine} {string.Join(' ', Cast)}";

    [JsonIgnore] public ImageSource PosterImage =>
        string.IsNullOrWhiteSpace(PosterUrl)
            ? AssetUris.Image($"Assets/Media/{ImdbId}-poster.jpg")
            : new BitmapImage(new Uri(PosterUrl));
    [JsonIgnore] public ImageSource BackdropImage =>
        string.IsNullOrWhiteSpace(BackdropUrl)
            ? AssetUris.Image($"Assets/Media/{ImdbId}-backdrop.jpg")
            : new BitmapImage(new Uri(BackdropUrl));
}
