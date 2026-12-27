using System.Text.Json;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

public sealed class Catalog
{
    private readonly Dictionary<string, MediaItem> _byId;
    private readonly Dictionary<string, MediaItem> _byImdb;

    private Catalog(List<MediaItem> items)
    {
        Items = items;
        _byId = items.ToDictionary(item => item.Id, StringComparer.OrdinalIgnoreCase);
        _byImdb = items
            .Where(item => !string.IsNullOrWhiteSpace(item.ImdbId))
            .GroupBy(item => item.ImdbId, StringComparer.OrdinalIgnoreCase)
            .ToDictionary(group => group.Key, group => group.First(), StringComparer.OrdinalIgnoreCase);
        Movies = items.Where(item => item.Kind == "movie").ToList();
        Series = items.Where(item => item.Kind == "series").ToList();
        Featured = items.Where(item => item.Featured).ToList();
    }

    public IReadOnlyList<MediaItem> Items { get; }
    public IReadOnlyList<MediaItem> Movies { get; }
    public IReadOnlyList<MediaItem> Series { get; }
    public IReadOnlyList<MediaItem> Featured { get; }

    public static Catalog Load()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Assets", "Data", "catalog.json");
        var options = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            ReadCommentHandling = JsonCommentHandling.Skip,
            AllowTrailingCommas = true,
        };
        var items = JsonSerializer.Deserialize<List<MediaItem>>(File.ReadAllText(path), options)
                    ?? throw new InvalidOperationException("catalog.json is empty");
        return new Catalog(items);
    }

    public MediaItem? Find(string? id) =>
        string.IsNullOrWhiteSpace(id) ? null : _byId.GetValueOrDefault(id);

    /// <summary>The curated catalog wins over an online item with the same IMDb id.</summary>
    public MediaItem? FindByImdb(string? imdbId) =>
        string.IsNullOrWhiteSpace(imdbId) ? null : _byImdb.GetValueOrDefault(imdbId);

    /// <summary>Registers a resolved online item so navigation, favorites and history can find it.</summary>
    public void RegisterOnline(MediaItem item)
    {
        if (!item.IsOnline || string.IsNullOrWhiteSpace(item.Id))
        {
            return;
        }

        _byId[item.Id] = item;
        if (!string.IsNullOrWhiteSpace(item.ImdbId))
        {
            _byImdb.TryAdd(item.ImdbId, item);
        }
    }

    public IReadOnlyList<MediaItem> Search(string? query, string? kind = null)
    {
        IEnumerable<MediaItem> items = Items;
        if (kind is "movie" or "series")
        {
            items = items.Where(item => item.Kind == kind);
        }

        if (!string.IsNullOrWhiteSpace(query))
        {
            var tokens = query.Split(' ', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries);
            items = items.Where(item => tokens.All(token =>
                item.SearchText.Contains(token, StringComparison.OrdinalIgnoreCase)));
        }

        return items.ToList();
    }
}
