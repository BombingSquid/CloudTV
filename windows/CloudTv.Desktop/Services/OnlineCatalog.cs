using System.Globalization;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.RegularExpressions;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Real metadata on top of two public Stremio addons:
///   - tmdb.elfhosted.com/zh (Chinese titles, descriptions, poster/backdrop, search)
///   - v3-cinemeta.strem.io (IMDb id -> TMDB id mapping, original title, cast)
/// Resolved items are cached in online-cache.json so favorites/history resolve offline.
/// </summary>
public sealed class OnlineCatalog
{
    private const string TmdbBase = "https://tmdb.elfhosted.com/zh";
    private const string CinemetaBase = "https://v3-cinemeta.strem.io";

    private static readonly JsonSerializerOptions CacheJson = new(JsonSerializerDefaults.Web)
    {
        WriteIndented = true,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    private static readonly Regex HoursRegex = new(@"(?<h>\d+)\s*h", RegexOptions.IgnoreCase | RegexOptions.Compiled);
    private static readonly Regex MinutesRegex = new(@"(?<m>\d+)\s*(?:min|分钟|分)", RegexOptions.IgnoreCase | RegexOptions.Compiled);

    private static readonly HttpClient Http = CreateClient();
    private readonly Catalog _catalog;
    private readonly string _cachePath;
    private readonly Dictionary<string, MediaItem> _cache = new(StringComparer.OrdinalIgnoreCase);
    private readonly object _cacheGate = new();

    public OnlineCatalog(Catalog catalog, string cachePath)
    {
        _catalog = catalog;
        _cachePath = cachePath;
        LoadCache();
    }

    private static HttpClient CreateClient()
    {
        var client = new HttpClient { Timeout = TimeSpan.FromSeconds(18) };
        client.DefaultRequestHeaders.UserAgent.ParseAdd("CloudTV-Windows/0.2 (prototype)");
        client.DefaultRequestHeaders.TryAddWithoutValidation("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.5");
        return client;
    }

    public IReadOnlyList<MediaItem> CachedItems
    {
        get
        {
            lock (_cacheGate)
            {
                return _cache.Values.Distinct().ToList();
            }
        }
    }

    public async Task<IReadOnlyList<MediaItem>> SearchAsync(string query, string? kind, CancellationToken token = default)
    {
        if (string.IsNullOrWhiteSpace(query))
        {
            return [];
        }

        var types = kind is "movie" or "series" ? [kind] : new[] { "movie", "series" };
        var tasks = types.Select(type => SearchTypeAsync(type, query.Trim(), token)).ToArray();
        try
        {
            await Task.WhenAll(tasks);
        }
        catch
        {
            // If one of the two addon calls succeeded, show what we have.
            if (tasks.All(task => task.IsFaulted || task.IsCanceled))
            {
                throw;
            }
        }

        return tasks
            .Where(task => task.IsCompletedSuccessfully)
            .SelectMany(task => task.Result)
            .ToList();
    }

    public async Task<IReadOnlyList<MediaItem>> GetTopAsync(string kind, CancellationToken token = default)
        => await GetCatalogPageAsync(kind, "tmdb.top", null, token);

    /// <summary>Generic Stremio catalog page from the TMDB addon (tmdb.top / tmdb.year / tmdb.trending / tmdb.latest).</summary>
    public async Task<IReadOnlyList<MediaItem>> GetCatalogPageAsync(
        string kind, string catalogId, string? extra, CancellationToken token = default)
    {
        var extraPart = string.IsNullOrWhiteSpace(extra) ? string.Empty : "/" + extra;
        var url = $"{TmdbBase}/catalog/{kind}/{catalogId}{extraPart}.json";
        var text = await GetStringAsync(url, token);
        using var document = JsonDocument.Parse(text);
        if (!document.RootElement.TryGetProperty("metas", out var metas) || metas.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var result = new List<MediaItem>();
        foreach (var meta in metas.EnumerateArray())
        {
            result.Add(BuildItem(meta, kind));
        }

        return result;
    }

    private async Task<IReadOnlyList<MediaItem>> SearchTypeAsync(string type, string query, CancellationToken token)
    {
        var escaped = Uri.EscapeDataString(query);
        var url = $"{TmdbBase}/catalog/{type}/tmdb.search/search={escaped}.json";
        var text = await GetStringAsync(url, token);
        using var document = JsonDocument.Parse(text);
        if (!document.RootElement.TryGetProperty("metas", out var metas) || metas.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var result = new List<MediaItem>();
        foreach (var meta in metas.EnumerateArray())
        {
            var item = BuildItem(meta, type);
            if (!string.IsNullOrWhiteSpace(item.Id))
            {
                result.Add(item);
            }
        }

        return result;
    }

    /// <summary>Resolve a tt… IMDb id or a tmdb:… id into a fully populated MediaItem.</summary>
    public async Task<MediaItem?> GetDetailsAsync(string id, CancellationToken token = default)
    {
        if (string.IsNullOrWhiteSpace(id))
        {
            return null;
        }

        if (_catalog.Find(id) is { } local)
        {
            return local;
        }

        lock (_cacheGate)
        {
            if (_cache.TryGetValue(id, out var cached))
            {
                return cached;
            }
        }

        MediaItem? item = null;
        if (id.StartsWith("tt", StringComparison.OrdinalIgnoreCase))
        {
            item = await ResolveFromImdbAsync(id, token);
        }
        else if (id.StartsWith("tmdb:", StringComparison.OrdinalIgnoreCase))
        {
            item = await ResolveFromTmdbIdAsync(id, token);
        }

        if (item is not null)
        {
            Register(item);
        }

        return item;
    }

    private sealed record CinemetaResult(JsonElement Meta, string Type);

    private async Task<MediaItem?> ResolveFromImdbAsync(string imdbId, CancellationToken token)
    {
        var movieTask = TryGetCinemetaAsync("movie", imdbId, token);
        var seriesTask = TryGetCinemetaAsync("series", imdbId, token);
        await Task.WhenAll(movieTask, seriesTask);
        var cinemeta = movieTask.Result ?? seriesTask.Result;
        if (cinemeta is null)
        {
            return null;
        }

        var tmdbNumber = GetInt(cinemeta.Meta, "moviedb_id");
        MediaItem? item = null;
        if (tmdbNumber > 0)
        {
            item = await TryResolveTmdbAsync(cinemeta.Type, $"tmdb:{tmdbNumber}", token);
        }

        item ??= BuildFromCinemeta(cinemeta);
        EnrichFromCinemeta(item, cinemeta);
        if (string.IsNullOrWhiteSpace(item.ImdbId))
        {
            item.ImdbId = imdbId;
        }

        item.Id = item.ImdbId;
        return item;
    }

    private async Task<MediaItem?> ResolveFromTmdbIdAsync(string tmdbId, CancellationToken token)
    {
        foreach (var type in new[] { "movie", "series" })
        {
            var item = await TryResolveTmdbAsync(type, tmdbId, token);
            if (item is not null)
            {
                return item;
            }
        }

        return null;
    }

    private async Task<MediaItem?> TryResolveTmdbAsync(string type, string tmdbId, CancellationToken token)
    {
        try
        {
            var text = await GetStringAsync($"{TmdbBase}/meta/{type}/{Uri.EscapeDataString(tmdbId)}.json", token);
            using var document = JsonDocument.Parse(text);
            if (!document.RootElement.TryGetProperty("meta", out var meta) || meta.ValueKind != JsonValueKind.Object)
            {
                return null;
            }

            return BuildItem(meta, type);
        }
        catch
        {
            return null;
        }
    }

    private async Task<CinemetaResult?> TryGetCinemetaAsync(string type, string imdbId, CancellationToken token)
    {
        try
        {
            var text = await GetStringAsync($"{CinemetaBase}/meta/{type}/{imdbId}.json", token);
            using var document = JsonDocument.Parse(text);
            if (document.RootElement.TryGetProperty("meta", out var meta) && meta.ValueKind == JsonValueKind.Object)
            {
                return new CinemetaResult(meta.Clone(), type);
            }
        }
        catch
        {
            // Movie ids and series ids overlap; a miss on one type is expected.
        }

        return null;
    }

    private static MediaItem BuildItem(JsonElement meta, string fallbackType)
    {
        var type = GetString(meta, "type") ?? fallbackType;
        var isSeries = type == "series";
        var imdbId = GetString(meta, "imdb_id") ?? string.Empty;
        var rawId = GetString(meta, "id") ?? string.Empty;
        var tmdbId = GetInt(meta, "tmdb_id");
        if (tmdbId == 0 && rawId.StartsWith("tmdb:", StringComparison.OrdinalIgnoreCase) &&
            int.TryParse(rawId.AsSpan(5), out var parsedTmdb))
        {
            tmdbId = parsedTmdb;
        }

        var title = GetString(meta, "name") ?? string.Empty;
        var year = ParseYear(meta);
        var item = new MediaItem
        {
            Id = !string.IsNullOrWhiteSpace(imdbId)
                ? imdbId
                : !string.IsNullOrWhiteSpace(rawId) ? rawId : $"tmdb:{tmdbId}",
            ImdbId = imdbId,
            Title = title,
            OriginalTitle = GetString(meta, "originalName") ?? title,
            Year = year,
            Kind = isSeries ? "series" : "movie",
            Rating = ParseDouble(GetString(meta, "imdbRating")),
            Runtime = FormatRuntime(GetString(meta, "runtime"), isSeries),
            Genres = GetStringArray(meta, "genres") is { Count: > 0 } genres
                ? genres
                : GetStringArray(meta, "genre"),
            Overview = GetString(meta, "description") ?? string.Empty,
            Cast = ReadCast(meta),
            Directors = ReadDirectors(meta),
            PosterUrl = GetString(meta, "poster") ?? string.Empty,
            BackdropUrl = GetString(meta, "background") ?? string.Empty,
            TmdbId = tmdbId,
            IsOnline = true,
            Accent = "#7DCCFF",
        };

        return item;
    }

    private static MediaItem BuildFromCinemeta(CinemetaResult cinemeta)
    {
        var meta = cinemeta.Meta;
        var isSeries = cinemeta.Type == "series";
        var imdbId = GetString(meta, "imdb_id") ?? GetString(meta, "id") ?? string.Empty;
        return new MediaItem
        {
            Id = imdbId,
            ImdbId = imdbId,
            Title = GetString(meta, "name") ?? string.Empty,
            OriginalTitle = GetString(meta, "name") ?? string.Empty,
            Year = ParseYear(meta),
            Kind = isSeries ? "series" : "movie",
            Rating = ParseDouble(GetString(meta, "imdbRating")),
            Runtime = FormatRuntime(GetString(meta, "runtime"), isSeries),
            Genres = GetStringArray(meta, "genres") is { Count: > 0 } genres
                ? genres
                : GetStringArray(meta, "genre"),
            Overview = GetString(meta, "description") ?? string.Empty,
            Cast = GetStringArray(meta, "cast").Take(4).ToList(),
            Directors = GetStringArray(meta, "director").Take(3).ToList(),
            PosterUrl = GetString(meta, "poster") ?? string.Empty,
            BackdropUrl = GetString(meta, "background") ?? string.Empty,
            TmdbId = GetInt(meta, "moviedb_id"),
            IsOnline = true,
            Accent = "#7DCCFF",
        };
    }

    private static void EnrichFromCinemeta(MediaItem item, CinemetaResult cinemeta)
    {
        var meta = cinemeta.Meta;
        var original = GetString(meta, "name");
        if (!string.IsNullOrWhiteSpace(original))
        {
            item.OriginalTitle = original;
        }

        var cast = GetStringArray(meta, "cast");
        // TMDB's zh payload has localised cast names; only fall back to Cinemeta's
        // (English) cast list when the item has none.
        if (cast.Count > 0 && item.Cast.Count == 0)
        {
            item.Cast = cast.Take(4).ToList();
        }

        var directors = GetStringArray(meta, "director");
        if (directors.Count > 0 && item.Directors.Count == 0)
        {
            item.Directors = directors.Take(3).ToList();
        }

        if (item.Year == 0)
        {
            item.Year = ParseYear(meta);
        }

        if (string.IsNullOrWhiteSpace(item.Overview))
        {
            item.Overview = GetString(meta, "description") ?? string.Empty;
        }

        if (string.IsNullOrWhiteSpace(item.PosterUrl))
        {
            item.PosterUrl = GetString(meta, "poster") ?? string.Empty;
        }

        if (string.IsNullOrWhiteSpace(item.BackdropUrl))
        {
            item.BackdropUrl = GetString(meta, "background") ?? string.Empty;
        }
    }

    private static List<string> ReadCast(JsonElement meta)
    {
        var extrasCast = new List<string>();
        if (meta.TryGetProperty("app_extras", out var extras) && extras.ValueKind == JsonValueKind.Object &&
            extras.TryGetProperty("cast", out var castArray) && castArray.ValueKind == JsonValueKind.Array)
        {
            foreach (var person in castArray.EnumerateArray())
            {
                if (person.ValueKind == JsonValueKind.Object && GetString(person, "name") is { Length: > 0 } name)
                {
                    extrasCast.Add(name);
                }
            }
        }

        if (extrasCast.Count > 0)
        {
            return extrasCast.Take(4).ToList();
        }

        return GetStringArray(meta, "cast").Take(4).ToList();
    }

    private static List<string> ReadDirectors(JsonElement meta)
    {
        var directors = GetStringArray(meta, "director");
        if (directors.Count > 0)
        {
            return directors.Take(3).ToList();
        }

        if (meta.TryGetProperty("app_extras", out var extras) && extras.ValueKind == JsonValueKind.Object &&
            extras.TryGetProperty("director", out var directorArray) && directorArray.ValueKind == JsonValueKind.Array)
        {
            foreach (var value in directorArray.EnumerateArray())
            {
                if (value.ValueKind == JsonValueKind.String && value.GetString() is { Length: > 0 } s)
                {
                    directors.Add(s);
                }
            }
        }

        return directors.Take(3).ToList();
    }

    private static string? GetString(JsonElement element, string name)
    {
        if (!element.TryGetProperty(name, out var value))
        {
            return null;
        }

        return value.ValueKind switch
        {
            JsonValueKind.String => value.GetString(),
            JsonValueKind.Number => value.GetRawText(),
            _ => null,
        };
    }

    private static int GetInt(JsonElement element, string name)
    {
        if (!element.TryGetProperty(name, out var value))
        {
            return 0;
        }

        if (value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out var number))
        {
            return number;
        }

        if (value.ValueKind == JsonValueKind.String && int.TryParse(value.GetString(), out number))
        {
            return number;
        }

        return 0;
    }

    private static double ParseDouble(string? text) =>
        double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out var value) ? value : 0;

    private static int ParseYear(JsonElement meta)
    {
        var raw = GetString(meta, "year");
        if (string.IsNullOrWhiteSpace(raw))
        {
            raw = GetString(meta, "releaseInfo");
        }

        return raw is { Length: >= 4 } && int.TryParse(raw.AsSpan(0, 4), out var year) ? year : 0;
    }

    private static List<string> GetStringArray(JsonElement element, string name)
    {
        var list = new List<string>();
        if (!element.TryGetProperty(name, out var array) || array.ValueKind != JsonValueKind.Array)
        {
            return list;
        }

        foreach (var value in array.EnumerateArray())
        {
            if (value.ValueKind == JsonValueKind.String && value.GetString() is { Length: > 0 } s)
            {
                list.Add(s);
            }
        }

        return list;
    }

    private static string FormatRuntime(string? raw, bool isSeries)
    {
        if (string.IsNullOrWhiteSpace(raw))
        {
            return string.Empty;
        }

        var hoursMatch = HoursRegex.Match(raw);
        var minutesMatch = MinutesRegex.Match(raw);
        var hours = hoursMatch.Success ? int.Parse(hoursMatch.Groups["h"].Value) : 0;
        var minutes = minutesMatch.Success ? int.Parse(minutesMatch.Groups["m"].Value) : 0;
        if (hours > 0 && minutes >= 60)
        {
            hours += minutes / 60;
            minutes %= 60;
        }

        if (hours == 0 && minutes == 0)
        {
            return raw;
        }

        var text = hours > 0 && minutes > 0
            ? $"{hours} 小时 {minutes} 分"
            : hours > 0 ? $"{hours} 小时" : $"{minutes} 分钟";
        return isSeries ? "单集 " + text : text;
    }

    private void Register(MediaItem item)
    {
        if (string.IsNullOrWhiteSpace(item.Id))
        {
            return;
        }

        lock (_cacheGate)
        {
            _cache[item.Id] = item;
            if (!string.IsNullOrWhiteSpace(item.ImdbId))
            {
                _cache[item.ImdbId] = item;
            }
        }

        _catalog.RegisterOnline(item);
        SaveCache();
    }

    private void LoadCache()
    {
        try
        {
            if (!File.Exists(_cachePath))
            {
                return;
            }

            var items = JsonSerializer.Deserialize<List<MediaItem>>(File.ReadAllText(_cachePath), CacheJson);
            if (items is null)
            {
                return;
            }

            foreach (var item in items)
            {
                if (item is null || string.IsNullOrWhiteSpace(item.Id))
                {
                    continue;
                }

                item.IsOnline = true;
                _cache[item.Id] = item;
                if (!string.IsNullOrWhiteSpace(item.ImdbId))
                {
                    _cache[item.ImdbId] = item;
                }

                _catalog.RegisterOnline(item);
            }
        }
        catch
        {
            // A corrupt cache must never stop the app from starting.
        }
    }

    private void SaveCache()
    {
        try
        {
            List<MediaItem> snapshot;
            lock (_cacheGate)
            {
                snapshot = _cache.Values.Distinct().TakeLast(120).ToList();
            }

            var directory = Path.GetDirectoryName(_cachePath);
            if (!string.IsNullOrEmpty(directory))
            {
                Directory.CreateDirectory(directory);
            }

            var temp = _cachePath + ".tmp";
            File.WriteAllText(temp, JsonSerializer.Serialize(snapshot, CacheJson));
            File.Move(temp, _cachePath, true);
        }
        catch
        {
            // Cache persistence is best-effort.
        }
    }

    private static async Task<string> GetStringAsync(string url, CancellationToken token)
    {
        using var response = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, token);
        response.EnsureSuccessStatusCode();
        return await response.Content.ReadAsStringAsync(token);
    }
}
