using System.Net;
using System.Text;
using System.Text.Json;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

public static class CloudShareService
{
    private static readonly HttpClient Http = CreateClient();
    private static readonly HashSet<string> VideoExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".mkv", ".mp4", ".m4v", ".ts", ".m2ts", ".avi", ".mov", ".webm", ".wmv",
    };

    private const string DesktopUserAgent =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36";

    private static HttpClient CreateClient()
    {
        var handler = new HttpClientHandler { AutomaticDecompression = DecompressionMethods.All, UseCookies = false, AllowAutoRedirect = false };
        return new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(25) };
    }

    public static async Task<IReadOnlyList<CloudShareFile>> ListFilesAsync(
        CloudShare share,
        CancellationToken token = default)
    {
        var shareId = share.Id;
        var password = share.Password;
        const string referer = "https://pan.quark.cn/";

        using var tokenJson = await PostJsonAsync(
            "https://drive.quark.cn/1/clouddrive/share/sharepage/token?pr=ucpro&fr=pc",
            new { pwd_id = shareId, passcode = password },
            new Dictionary<string, string> { ["Referer"] = referer },
            token);
        var stoken = TryGetString(tokenJson.RootElement, "data", "stoken")
                     ?? throw new InvalidOperationException("无法读取分享，请检查提取码和分享有效期。");

        var files = new List<CloudShareFile>();
        var queue = new Queue<(string Fid, string Path, int Page)>();
        queue.Enqueue(("0", string.Empty, 1));
        var visited = 0;

        while (queue.Count > 0 && visited < 14)
        {
            token.ThrowIfCancellationRequested();
            var (parent, path, page) = queue.Dequeue();
            visited++;
            var url = "https://drive.quark.cn/1/clouddrive/share/sharepage/detail?pr=ucpro&fr=pc" +
                      "&pwd_id=" + Uri.EscapeDataString(shareId) +
                      "&stoken=" + Uri.EscapeDataString(stoken) +
                      "&pdir_fid=" + Uri.EscapeDataString(parent) +
                      "&force=0&_page=" + page + "&_size=100&_sort=" +
                      Uri.EscapeDataString("file_type:asc,file_name:asc");
            using var detail = await GetJsonAsync(url, new Dictionary<string, string> { ["Referer"] = referer }, token);
            if (!detail.RootElement.TryGetProperty("data", out var data) ||
                !data.TryGetProperty("list", out var list) ||
                list.ValueKind != JsonValueKind.Array)
            {
                continue;
            }

            if (list.GetArrayLength() == 100 && page < 10)
            {
                queue.Enqueue((parent, path, page + 1));
            }

            foreach (var item in list.EnumerateArray())
            {
                var name = ReadString(item, "file_name") ?? string.Empty;
                var fid = ReadString(item, "fid") ?? string.Empty;
                if (fid.Length == 0 || name.Length == 0)
                {
                    continue;
                }

                var isDirectory = item.TryGetProperty("dir", out var dir) && dir.ValueKind == JsonValueKind.True;
                if (isDirectory)
                {
                    if (visited < 14)
                    {
                        queue.Enqueue((fid, path + name + "/", 1));
                    }

                    continue;
                }

                var size = item.TryGetProperty("size", out var sizeElement) && long.TryParse(sizeElement.ToString(), out var sizeValue)
                    ? sizeValue
                    : 0;
                if (IsVideo(name) && size > 5 * 1024 * 1024)
                {
                    files.Add(new CloudShareFile
                    {
                        Name = name,
                        Path = path,
                        Size = size,
                        Fid = fid,
                        ParentId = parent,
                        Share = share,
                    });
                }
            }
        }

        return files.DistinctBy(file => file.Fid).OrderByDescending(file => file.Size).ToList();
    }

    private static async Task<JsonDocument> PostJsonAsync(
        string url,
        object body,
        Dictionary<string, string> headers,
        CancellationToken token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, url);
        request.Content = new StringContent(JsonSerializer.Serialize(body), Encoding.UTF8, "application/json");
        ApplyHeaders(request, headers);
        using var response = await Http.SendAsync(request, token);
        var text = await response.Content.ReadAsStringAsync(token);
        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"网盘 API 返回 {(int)response.StatusCode}。");
        }

        return JsonDocument.Parse(text);
    }

    private static async Task<JsonDocument> GetJsonAsync(
        string url,
        Dictionary<string, string> headers,
        CancellationToken token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        ApplyHeaders(request, headers);
        using var response = await Http.SendAsync(request, token);
        var text = await response.Content.ReadAsStringAsync(token);
        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"网盘 API 返回 {(int)response.StatusCode}。");
        }

        return JsonDocument.Parse(text);
    }

    private static void ApplyHeaders(HttpRequestMessage request, Dictionary<string, string> headers)
    {
        request.Headers.TryAddWithoutValidation("User-Agent", DesktopUserAgent);
        request.Headers.Accept.ParseAdd("application/json");
        foreach (var (key, value) in headers)
        {
            request.Headers.TryAddWithoutValidation(key, value);
        }
    }

    private static bool IsVideo(string name)
    {
        var extension = Path.GetExtension(name);
        return extension.Length > 0 && VideoExtensions.Contains(extension);
    }

    private static string ReadString(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? string.Empty
            : string.Empty;

    private static string? TryGetString(JsonElement root, params string[] path)
    {
        var current = root;
        foreach (var segment in path)
        {
            if (!current.TryGetProperty(segment, out current))
            {
                return null;
            }
        }

        return current.ValueKind == JsonValueKind.String ? current.GetString() : null;
    }
}
