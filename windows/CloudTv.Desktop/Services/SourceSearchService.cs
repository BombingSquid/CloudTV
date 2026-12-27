using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Real free-magnet source search. Torrentio (IMDb based) and Knaben (title/year
/// search) are queried in parallel; results are filtered, de-duplicated by info
/// hash and annotated with the same quality signals CloudTV shows on Android.
/// Selecting a row starts a real P2P stream - nothing here plays a trailer.
/// </summary>
public static class SourceSearchService
{
    private const string TorrentioBase = "https://torrentio.strem.fun";
    private const string KnabenApi = "https://api.knaben.org/v2/search";

    private static readonly HttpClient Http = CreateClient();
    private static readonly Regex HashRegex = new("^[0-9a-fA-F]{40}$", RegexOptions.Compiled);
    private static readonly Regex TorrentioSeeders = new(@"👤\s*(\d+)", RegexOptions.Compiled);
    private static readonly Regex TorrentioSize = new(@"💾\s*(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB)\b", RegexOptions.Compiled);
    private static readonly Regex YearRegex = new(@"(?<!\d)((?:19|20)\d{2})(?!\d)", RegexOptions.Compiled);
    private static readonly Regex ResolutionRegex = new(@"(?<!\d)(2160p|1440p|1080p|720p|480p|4k|uhd)(?!\d)", RegexOptions.IgnoreCase | RegexOptions.Compiled);

    private static readonly string[] DefaultTrackers =
    [
        "udp://tracker.opentrackr.org:1337/announce",
        "udp://open.stealth.si:80/announce",
        "udp://tracker.torrent.eu.org:451/announce",
        "udp://exodus.desync.com:6969/announce",
        "udp://tracker.openbittorrent.com:6969/announce",
        "udp://open.demonii.com:1337/announce",
        "udp://tracker.tiny-vps.com:6969/announce",
        "udp://tracker.theoks.net:6969/announce",
        "udp://tracker.dler.org:6969/announce",
    ];

    private static readonly HashSet<string> StopWords = new(StringComparer.OrdinalIgnoreCase)
    {
        "the", "a", "an", "of", "and", "or", "part",
    };

    private static HttpClient CreateClient()
    {
        var client = new HttpClient { Timeout = TimeSpan.FromSeconds(18) };
        client.DefaultRequestHeaders.UserAgent.ParseAdd("CloudTV-Windows/0.2 (prototype)");
        return client;
    }

    public static async Task<IReadOnlyList<SourceCandidate>> SearchAsync(
        MediaItem item,
        int season,
        int episode,
        AppSettings settings,
        CancellationToken token = default)
    {
        if (item.IsSeries && (season <= 0 || episode <= 0))
        {
            throw new InvalidOperationException("剧集片源需要先选择季和集。");
        }

        var drafts = new List<CandidateDraft>();
        var errors = new List<Exception>();
        var tasks = new List<Task<List<CandidateDraft>>>();

        if (settings.EnableTorrentio && item.ImdbId.StartsWith("tt", StringComparison.OrdinalIgnoreCase))
        {
            tasks.Add(RunSafeAsync(() => SearchTorrentioAsync(item, season, episode, token), errors));
        }

        if (settings.EnableKnaben)
        {
            tasks.Add(RunSafeAsync(() => SearchKnabenAsync(item, season, episode, token), errors));
        }

        if (tasks.Count == 0)
        {
            throw new InvalidOperationException("没有启用的片源搜索来源。请到「设置 → 片源搜索来源」开启 Torrentio 或 Knaben。");
        }

        var results = await Task.WhenAll(tasks);
        drafts.AddRange(results.SelectMany(list => list));

        var merged = Merge(drafts);
        if (merged.Count == 0 && errors.Count == tasks.Count)
        {
            throw new InvalidOperationException("片源搜索暂时不可用，请检查网络后重试。");
        }

        return merged
            .Select(ToCandidate)
            .OrderByDescending(source => source.Seeders ?? -1)
            .ThenByDescending(source => source.Score)
            .Take(24)
            .ToList();
    }

    private static async Task<List<CandidateDraft>> RunSafeAsync(
        Func<Task<List<CandidateDraft>>> action,
        List<Exception> errors)
    {
        try
        {
            return await action();
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            lock (errors)
            {
                errors.Add(ex);
            }

            return [];
        }
    }

    // ------------------------------------------------------------------ Torrentio

    private static async Task<List<CandidateDraft>> SearchTorrentioAsync(
        MediaItem item,
        int season,
        int episode,
        CancellationToken token)
    {
        var type = item.IsSeries ? "series" : "movie";
        var videoId = item.IsSeries ? $"{item.ImdbId}:{season}:{episode}" : item.ImdbId;
        var url = $"{TorrentioBase}/stream/{type}/{videoId}.json";
        using var response = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, token);
        response.EnsureSuccessStatusCode();
        await using var stream = await response.Content.ReadAsStreamAsync(token);
        using var document = await JsonDocument.ParseAsync(stream, cancellationToken: token);
        if (!document.RootElement.TryGetProperty("streams", out var streams) || streams.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var drafts = new List<CandidateDraft>();
        foreach (var entry in streams.EnumerateArray())
        {
            if (entry.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            var hash = JsonUtil.String(entry, "infoHash")?.Trim();
            if (string.IsNullOrWhiteSpace(hash) || !HashRegex.IsMatch(hash))
            {
                continue;
            }

            var title = JsonUtil.String(entry, "title") ?? string.Empty;
            var filename = string.Empty;
            if (entry.TryGetProperty("behaviorHints", out var hints) && hints.ValueKind == JsonValueKind.Object)
            {
                filename = JsonUtil.String(hints, "filename") ?? string.Empty;
            }

            if (string.IsNullOrWhiteSpace(filename))
            {
                filename = title.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                    .FirstOrDefault() ?? string.Empty;
            }

            filename = filename.Trim();
            if (filename.Length is < 8 or > 512)
            {
                continue;
            }

            var seedsMatch = TorrentioSeeders.Match(title);
            var sizeMatch = TorrentioSize.Match(title);
            if (!seedsMatch.Success || !sizeMatch.Success)
            {
                continue;
            }

            if (!int.TryParse(seedsMatch.Groups[1].Value, NumberStyles.Integer, CultureInfo.InvariantCulture, out var seeders))
            {
                continue;
            }

            if (!double.TryParse(sizeMatch.Groups[1].Value, NumberStyles.Float, CultureInfo.InvariantCulture, out var amount))
            {
                continue;
            }

            var power = sizeMatch.Groups[2].Value switch
            {
                "KB" => 1,
                "MB" => 2,
                "GB" => 3,
                "TB" => 4,
                _ => 0,
            };
            long bytes;
            try
            {
                bytes = (long)Math.Round(amount * Math.Pow(1024, power));
            }
            catch (OverflowException)
            {
                continue;
            }

            if (bytes < 20L * 1024 * 1024 || seeders < 0)
            {
                continue;
            }

            if (LooksLikeExtra(filename))
            {
                continue;
            }

            int? fileIndex = null;
            if (entry.TryGetProperty("fileIdx", out var idxElement) && idxElement.ValueKind == JsonValueKind.Number &&
                idxElement.TryGetInt32(out var parsedIndex) && parsedIndex >= 0)
            {
                fileIndex = parsedIndex;
            }

            drafts.Add(new CandidateDraft
            {
                Hash = hash.ToLowerInvariant(),
                FileName = filename,
                Bytes = bytes,
                Seeders = seeders,
                FileIndex = fileIndex,
                Origin = "Torrentio",
            });
        }

        return drafts;
    }

    // --------------------------------------------------------------------- Knaben

    private static async Task<List<CandidateDraft>> SearchKnabenAsync(
        MediaItem item,
        int season,
        int episode,
        CancellationToken token)
    {
        var names = new List<string>();
        if (!string.IsNullOrWhiteSpace(item.OriginalTitle))
        {
            names.Add(item.OriginalTitle);
        }

        if (!string.IsNullOrWhiteSpace(item.Title) &&
            !names.Contains(item.Title, StringComparer.OrdinalIgnoreCase))
        {
            names.Add(item.Title);
        }

        var suffix = item.IsSeries
            ? $"S{season:00}E{episode:00}"
            : item.Year > 0 ? item.Year.ToString(CultureInfo.InvariantCulture) : string.Empty;

        var queries = names
            .Where(name => !string.IsNullOrWhiteSpace(name))
            .Select(name => $"{name} {suffix}".Trim())
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .Take(2)
            .ToList();

        var all = new List<CandidateDraft>();
        foreach (var query in queries)
        {
            token.ThrowIfCancellationRequested();
            var url = KnabenApi + "?" + string.Join("&",
                $"q={Uri.EscapeDataString(query)}",
                "o=seeders",
                "d=desc",
                "s=60",
                "c=2000000,3000000,6000000");

            using var response = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, token);
            response.EnsureSuccessStatusCode();
            await using var stream = await response.Content.ReadAsStreamAsync(token);
            using var document = await JsonDocument.ParseAsync(stream, cancellationToken: token);
            if (!document.RootElement.TryGetProperty("hits", out var hits) || hits.ValueKind != JsonValueKind.Array)
            {
                continue;
            }

            foreach (var hit in hits.EnumerateArray())
            {
                if (hit.ValueKind != JsonValueKind.Object)
                {
                    continue;
                }

                var title = JsonUtil.String(hit, "title")?.Trim();
                var hash = JsonUtil.String(hit, "hash")?.Trim();
                if (string.IsNullOrWhiteSpace(title) || string.IsNullOrWhiteSpace(hash) || !HashRegex.IsMatch(hash))
                {
                    continue;
                }

                if (!JsonUtil.Long(hit, "bytes", out var bytes) || bytes < 20L * 1024 * 1024)
                {
                    continue;
                }

                var seeders = (int)Math.Clamp(JsonUtil.Long(hit, "liveSeeders", out var live) && live > 0 ? live : JsonUtil.Long(hit, "seeders", out var listed) ? listed : 0, 0, int.MaxValue);
                if (LooksLikeExtra(title))
                {
                    continue;
                }

                if (!Matches(item, title, season, episode))
                {
                    continue;
                }

                var magnetUrl = JsonUtil.String(hit, "magnetUrl") ?? string.Empty;
                all.Add(new CandidateDraft
                {
                    Hash = hash.ToLowerInvariant(),
                    FileName = title,
                    Bytes = bytes,
                    Seeders = seeders,
                    MagnetUri = string.IsNullOrWhiteSpace(magnetUrl)
                        ? BuildMagnet(hash.ToLowerInvariant(), title)
                        : magnetUrl,
                    Origin = "Knaben",
                });
            }
        }

        return all;
    }

    private static bool LooksLikeExtra(string name) =>
        Regex.IsMatch(name, @"(?i)(?:^|[.\s_\-\[\(])(trailer|teaser|sample)(?:[.\s_\]\)\-]|$)");

    private static bool Matches(MediaItem item, string candidateName, int season, int episode)
    {
        if (item.IsSeries && !EpisodeMatches(candidateName, season, episode))
        {
            return false;
        }

        if (item.Year > 0)
        {
            var years = YearRegex.Matches(candidateName).Select(match => match.Groups[1].Value).ToList();
            if (years.Count > 0 && !years.Contains(item.Year.ToString(CultureInfo.InvariantCulture)))
            {
                return false;
            }
        }

        var candidateTokens = Normalize(candidateName);
        if (candidateTokens.Count == 0)
        {
            return false;
        }

        return NameMatches(item.Title, candidateTokens) ||
               NameMatches(item.OriginalTitle, candidateTokens);
    }

    private static bool NameMatches(string name, HashSet<string> candidateTokens)
    {
        if (string.IsNullOrWhiteSpace(name))
        {
            return false;
        }

        var tokens = Normalize(name)
            .Where(token => !StopWords.Contains(token) && token.Length >= 2)
            .ToList();
        if (tokens.Count == 0)
        {
            return false;
        }

        return tokens.All(candidateTokens.Contains);
    }

    private static HashSet<string> Normalize(string value)
    {
        var builder = new StringBuilder(value.Length);
        foreach (var ch in value.ToLowerInvariant())
        {
            builder.Append(char.IsLetterOrDigit(ch) ? ch : ' ');
        }

        return builder.ToString()
            .Split(' ', StringSplitOptions.RemoveEmptyEntries)
            .ToHashSet(StringComparer.Ordinal);
    }

    private static bool EpisodeMatches(string name, int season, int episode)
    {
        var sPattern = $@"(?<![a-z0-9])s0*{season}[ ._\-]*e0*{episode}(?![0-9])";
        if (Regex.IsMatch(name, sPattern, RegexOptions.IgnoreCase))
        {
            return true;
        }

        var xPattern = $@"(?:^|[^0-9]){season}x0*{episode}(?![0-9])";
        return Regex.IsMatch(name, xPattern, RegexOptions.IgnoreCase);
    }

    // ----------------------------------------------------------- merge and score

    private sealed class CandidateDraft
    {
        public string Hash { get; init; } = string.Empty;
        public string FileName { get; init; } = string.Empty;
        public long Bytes { get; init; }
        public int Seeders { get; set; }
        public int? FileIndex { get; set; }
        public string? MagnetUri { get; set; }
        public string Origin { get; set; } = string.Empty;
    }

    private static List<CandidateDraft> Merge(List<CandidateDraft> drafts)
    {
        var merged = new Dictionary<string, CandidateDraft>(StringComparer.OrdinalIgnoreCase);
        foreach (var draft in drafts)
        {
            // Torrentio can list several files from the same torrent. A different
            // fileIdx is a different playable file, so it must not collapse into
            // one row. Knaben rows (fileIdx == null) still merge by info hash.
            var key = draft.FileIndex is int index ? $"{draft.Hash}:{index}" : draft.Hash;
            if (!merged.TryGetValue(key, out var current))
            {
                merged[key] = draft;
                continue;
            }

            current.Seeders = Math.Max(current.Seeders, draft.Seeders);
            current.FileIndex ??= draft.FileIndex;
            if (string.IsNullOrWhiteSpace(current.MagnetUri))
            {
                current.MagnetUri = draft.MagnetUri;
            }

            if (!current.Origin.Contains(draft.Origin, StringComparison.OrdinalIgnoreCase))
            {
                current.Origin += " + " + draft.Origin;
            }
        }

        return merged.Values.ToList();
    }

    private static SourceCandidate ToCandidate(CandidateDraft draft)
    {
        var quality = ParseQuality(draft.FileName);
        return new SourceCandidate
        {
            Id = draft.FileIndex is int index ? $"{draft.Hash}-{index}" : draft.Hash,
            ProviderId = "magnet",
            ProviderName = "免费磁力",
            ProviderGlyph = "磁",
            ProviderColor = "#D9772E",
            FileName = draft.FileName,
            Tags = quality.Tags,
            SizeText = FormatBytes(draft.Bytes),
            Audio = quality.Audio,
            Subtitle = quality.Subtitle,
            Score = quality.Score,
            Seeders = draft.Seeders,
            InfoHash = draft.Hash,
            MagnetUri = string.IsNullOrWhiteSpace(draft.MagnetUri) ? BuildMagnet(draft.Hash, draft.FileName) : draft.MagnetUri,
            FileIndex = draft.FileIndex,
            Origin = draft.Origin,
        };
    }

    private static string BuildMagnet(string hash, string displayName)
    {
        var builder = new StringBuilder("magnet:?xt=urn:btih:").Append(hash)
            .Append("&dn=").Append(Uri.EscapeDataString(displayName));
        foreach (var tracker in DefaultTrackers)
        {
            builder.Append("&tr=").Append(Uri.EscapeDataString(tracker));
        }

        return builder.ToString();
    }

    private static string FormatBytes(long bytes)
    {
        const double kb = 1024;
        const double mb = kb * 1024;
        const double gb = mb * 1024;
        const double tb = gb * 1024;
        if (bytes >= tb) return (bytes / tb).ToString("0.00", CultureInfo.InvariantCulture) + " TB";
        if (bytes >= gb) return (bytes / gb).ToString("0.0", CultureInfo.InvariantCulture) + " GB";
        if (bytes >= mb) return Math.Round(bytes / mb).ToString("0", CultureInfo.InvariantCulture) + " MB";
        return Math.Round(bytes / kb).ToString("0", CultureInfo.InvariantCulture) + " KB";
    }

    private sealed record QualityInfo(int Score, List<string> Tags, string Audio, string Subtitle);

    private static QualityInfo ParseQuality(string name)
    {
        var lower = name.ToLowerInvariant();
        var tags = new List<string>();

        void Add(string tag)
        {
            if (!tags.Contains(tag))
            {
                tags.Add(tag);
            }
        }

        var score = 10;
        var resolution = ResolutionRegex.Match(lower);
        switch (resolution.Success ? resolution.Groups[1].Value : string.Empty)
        {
            case "2160p":
            case "4k":
            case "uhd":
                Add("4K");
                score += 50;
                break;
            case "1440p":
                Add("1440P");
                score += 42;
                break;
            case "1080p":
                Add("1080P");
                score += 28;
                break;
            case "720p":
                Add("720P");
                score += 16;
                break;
            case "480p":
                Add("480P");
                score += 4;
                break;
        }

        var isDv = Regex.IsMatch(lower, @"(?<![a-z])dv(?![a-z])") || Regex.IsMatch(lower, @"dolby[ ._-]?vision");
        var isHdr = Regex.IsMatch(lower, @"(?<![a-z])hdr(?:10\+?)?(?![a-z])");
        if (isDv)
        {
            Add("杜比视界");
            score += 12;
        }
        else if (lower.Contains("hdr10+"))
        {
            Add("HDR10+");
            score += 8;
        }
        else if (isHdr)
        {
            Add("HDR");
            score += 5;
        }

        if (lower.Contains("remux"))
        {
            Add("REMUX");
            score += 12;
        }

        if (lower.Contains("bluray") || lower.Contains("blu-ray") || lower.Contains("bdrip"))
        {
            Add("蓝光");
            score += 4;
        }
        else if (lower.Contains("web-dl") || lower.Contains("webdl"))
        {
            Add("WEB-DL");
            score += 2;
        }
        else if (lower.Contains("webrip") || lower.Contains("web-rip"))
        {
            Add("WEBRip");
            score += 1;
        }

        if (lower.Contains("x265") || lower.Contains("hevc") || lower.Contains("h.265"))
        {
            Add("HEVC");
            score += 2;
        }
        else if (lower.Contains("x264") || lower.Contains("h.264") || lower.Contains("avc"))
        {
            Add("H.264");
        }

        var audio = ParseAudio(lower);
        var subtitle = HasChineseSubtitle(lower) ? "含中文字幕" : "字幕未注明";
        return new QualityInfo(score, tags.Take(6).ToList(), audio, subtitle);
    }

    private static string ParseAudio(string lower)
    {
        string codec;
        if (lower.Contains("truehd"))
        {
            codec = "TrueHD";
        }
        else if (lower.Contains("dts-hd ma") || lower.Contains("dts-hd.ma") || lower.Contains("dts-hd"))
        {
            codec = "DTS-HD";
        }
        else if (lower.Contains("dts"))
        {
            codec = "DTS";
        }
        else if (lower.Contains("ddp") || lower.Contains("dd+") || lower.Contains("eac3") || lower.Contains("e-ac3"))
        {
            codec = "DDP";
        }
        else if (lower.Contains("ac3") || lower.Contains("ac-3"))
        {
            codec = "AC3";
        }
        else if (lower.Contains("aac"))
        {
            codec = "AAC";
        }
        else if (lower.Contains("flac"))
        {
            codec = "FLAC";
        }
        else
        {
            return "音轨未注明";
        }

        if (lower.Contains("atmos"))
        {
            codec += " Atmos";
        }

        var channel = Regex.Match(lower, @"(?<!\d)([257])\.[01](?!\d)");
        return channel.Success ? $"{codec} {channel.Value}" : codec;
    }

    private static bool HasChineseSubtitle(string lower) =>
        lower.Contains("中字") || lower.Contains("中英") || lower.Contains("简中") || lower.Contains("繁中") ||
        lower.Contains("双语") || Regex.IsMatch(lower, @"(?<![a-z])(chs|cht)(?![a-z])");
}

internal static class JsonUtil
{
    public static string? String(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;

    public static bool Long(JsonElement element, string name, out long value)
    {
        value = 0;
        if (!element.TryGetProperty(name, out var property))
        {
            return false;
        }

        if (property.ValueKind == JsonValueKind.Number)
        {
            return property.TryGetInt64(out value);
        }

        return property.ValueKind == JsonValueKind.String &&
               long.TryParse(property.GetString(), out value);
    }
}
