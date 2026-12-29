using System.Net;
using System.Text.Json;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>Public Stremio OpenSubtitles v3 addon: search + download (UTF-8).</summary>
public static class OnlineSubtitleService
{
    private static readonly HttpClient Http = CreateClient();

    private static HttpClient CreateClient()
    {
        var handler = new HttpClientHandler { AutomaticDecompression = DecompressionMethods.All };
        return new HttpClient(handler)
        {
            Timeout = TimeSpan.FromSeconds(25),
            MaxResponseContentBufferSize = 8 * 1024 * 1024,
        };
    }

    public static async Task<IReadOnlyList<OnlineSubtitle>> SearchAsync(
        MediaItem media,
        int season,
        int episode,
        CancellationToken token = default)
    {
        if (string.IsNullOrWhiteSpace(media.ImdbId) ||
            !media.ImdbId.StartsWith("tt", StringComparison.OrdinalIgnoreCase))
        {
            return [];
        }

        var kind = media.IsSeries ? "series" : "movie";
        var id = media.ImdbId.Trim();
        if (media.IsSeries)
        {
            id += $":{Math.Max(1, season)}:{Math.Max(1, episode)}";
        }

        var url = $"https://opensubtitles-v3.strem.io/subtitles/{kind}/{Uri.EscapeDataString(id)}.json";
        using var response = await Http.GetAsync(url, token);
        if (response.StatusCode == HttpStatusCode.NotFound)
        {
            return [];
        }

        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"OpenSubtitles 返回 {(int)response.StatusCode}。");
        }

        using var document = JsonDocument.Parse(await response.Content.ReadAsStringAsync(token));
        if (!document.RootElement.TryGetProperty("subtitles", out var subtitles) ||
            subtitles.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var results = new List<OnlineSubtitle>();
        foreach (var item in subtitles.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            var subtitleUrl = ReadString(item, "url");
            if (!Uri.TryCreate(subtitleUrl, UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps)
            {
                continue;
            }

            results.Add(new OnlineSubtitle
            {
                Id = ReadString(item, "id") is { Length: > 0 } idValue ? idValue : subtitleUrl.GetHashCode().ToString(),
                Url = subtitleUrl,
                Language = ReadString(item, "lang"),
                FileName = ReadString(item, "subtitleFileName"),
                ReleaseName = ReadString(item, "movieReleaseName"),
                Encoding = ReadString(item, "SubEncoding"),
                Fps = item.TryGetProperty("fpsMilli", out var fpsElement) &&
                      fpsElement.ValueKind == JsonValueKind.Number && fpsElement.TryGetDouble(out var fps) ? fps / 1000 : 0,
            });
        }

        return results
            .OrderBy(subtitle => subtitle.LanguageLabel == "中文" ? 0 : subtitle.LanguageLabel == "English" ? 1 : 2)
            .Take(40)
            .ToList();
    }

    public static async Task<string> DownloadAsync(
        OnlineSubtitle subtitle,
        string storageRoot,
        CancellationToken token = default)
    {
        var extension = Path.GetExtension(subtitle.FileName).ToLowerInvariant();
        if (!SubtitleAlignmentService.FileTypes.Contains(extension))
        {
            extension = ".srt";
        }

        var directory = Path.Combine(storageRoot, "subtitles");
        Directory.CreateDirectory(directory);
        var fileId = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(
            System.Text.Encoding.UTF8.GetBytes(subtitle.Url)));
        var path = Path.Combine(directory, fileId + extension);
        using var response = await Http.GetAsync(subtitle.Url, token);
        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"下载字幕失败：HTTP {(int)response.StatusCode}。");
        }

        var temporary = Path.Combine(directory, Guid.NewGuid().ToString("N") + extension);
        try
        {
            await File.WriteAllBytesAsync(temporary, await response.Content.ReadAsByteArrayAsync(token), token);
            if (!await Task.Run(() => SubtitleAlignmentService.HasReadableCues(temporary), token))
            {
                throw new InvalidOperationException("未能识别在线字幕的时间轴。");
            }
            File.Move(temporary, path, overwrite: true);
            return path;
        }
        finally
        {
            File.Delete(temporary);
        }
    }

    private static string ReadString(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? string.Empty
            : string.Empty;
}
