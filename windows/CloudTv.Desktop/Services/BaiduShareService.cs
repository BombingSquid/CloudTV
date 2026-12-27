using System.Net;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Anonymous-ish Baidu share page reader using the logged-in browser cookies.
/// Baidu's own share page gives bdstoken/share_uk/shareid; share/list then
/// returns the top-level entries. Passworded shares go through share/verify.
/// Nested shared folders and transfer are not implemented yet.
/// </summary>
public static class BaiduShareService
{
    // Baidu now sends the old mobile/netdisk UA from /s/<id> to /wap/init,
    // whose page has no bdstoken (so share/list cannot be called). The desktop
    // page at /share/init still contains bdstoken / share_uk / shareid.
    private const string SharePageUa =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36";

    private static readonly HttpClient Http = new(
        new HttpClientHandler
        {
            AutomaticDecompression = DecompressionMethods.All,
            AllowAutoRedirect = false,
        })
    {
        Timeout = TimeSpan.FromSeconds(30),
    };

    private static readonly HashSet<string> VideoExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".mkv", ".mp4", ".m4v", ".ts", ".m2ts", ".avi", ".mov", ".webm", ".wmv",
    };

    public static async Task<IReadOnlyList<CloudShareFile>> ListFilesAsync(
        CloudShare share,
        CancellationToken token = default)
    {
        var session = CloudCredentialStore.Get("baidu")
                      ?? throw new InvalidOperationException("请先到「设置 → 网盘连接」扫码登录百度网盘。");
        var feature = GetFeature(share.Url);
        var cookie = session.Cookie;

        var page = await GetAsync(
            "https://pan.baidu.com/s/" + Uri.EscapeDataString(feature),
            cookie,
            SharePageUa,
            "https://pan.baidu.com/disk/home",
            token);
        var html = page.Body;
        if (html.Contains("error-404", StringComparison.Ordinal) ||
            html.Contains("platform-non-found", StringComparison.Ordinal) ||
            html.Contains("百度网盘-链接不存在", StringComparison.Ordinal) ||
            html.Contains("分享的文件已经被取消", StringComparison.Ordinal))
        {
            throw new InvalidOperationException("这个百度网盘分享链接已失效或不存在。");
        }

        var bdstoken = Regex.Match(html, "\"bdstoken\"\\s*:\\s*\"([^\"]+)\"").Groups[1].Value;
        var shareUk = Regex.Match(html, "\"share_uk\"\\s*:\\s*\"?(\\d+)\"?").Groups[1].Value;
        var shareId = Regex.Match(html, "\"shareid\"\\s*:\\s*\"?(\\d+)\"?").Groups[1].Value;
        if (bdstoken.Length == 0 || shareUk.Length == 0 || shareId.Length == 0)
        {
            throw new InvalidOperationException(
                $"分享页没有返回有效的百度分享 token（len={html.Length}, loginstate={html.Contains("loginstate", StringComparison.Ordinal)}），可能需要重新登录百度网盘。");
        }

        if (!string.IsNullOrWhiteSpace(share.Password))
        {
            var verifyUrl =
                "https://pan.baidu.com/share/verify?shareid=" + Uri.EscapeDataString(shareId) +
                "&time=" + DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() +
                "&clienttype=1&uk=" + Uri.EscapeDataString(shareUk);
            var verify = await PostFormAsync(
                verifyUrl,
                cookie,
                SharePageUa,
                "https://pan.baidu.com/s/" + feature,
                new Dictionary<string, string>
                {
                    ["pwd"] = share.Password,
                    ["vcode"] = "null",
                    ["vcode_str"] = "null",
                    ["bdstoken"] = bdstoken,
                },
                token);
            using var verifyJson = JsonDocument.Parse(verify.Body);
            var errno = ReadInt(verifyJson.RootElement, "errno");
            if (errno != 0)
            {
                throw new InvalidOperationException(errno == -9 ? "百度网盘提取码错误。" : $"百度网盘分享验证失败（errno {errno}）。");
            }

            cookie += "; " + string.Join("; ", verify.SetCookies);
        }

        var files = new List<CloudShareFile>();
        var directories = new Queue<string>();
        directories.Enqueue(null!);
        var visited = new HashSet<string>(StringComparer.Ordinal);
        while (directories.Count > 0 && visited.Count < 24)
        {
            var directory = directories.Dequeue();
            var directoryKey = directory ?? string.Empty;
            if (!visited.Add(directoryKey))
            {
                continue;
            }

            var listUrl =
                "https://pan.baidu.com/share/list?bdstoken=" + Uri.EscapeDataString(bdstoken) +
                "&root=" + (directory is null ? "1" : "0") +
                "&web=5&app_id=250528&shorturl=" +
                Uri.EscapeDataString(feature.StartsWith('1') ? feature[1..] : feature) +
                "&channel=chunlei&page=1&num=100&order=time&desc=1" +
                (directory is null ? string.Empty : "&dir=" + Uri.EscapeDataString(directory));
            var list = await GetAsync(
                listUrl, cookie, SharePageUa,
                "https://pan.baidu.com/s/" + feature, token);
            using var document = JsonDocument.Parse(list.Body);
            if (ReadInt(document.RootElement, "errno") != 0 ||
                !document.RootElement.TryGetProperty("list", out var entries) ||
                entries.ValueKind != JsonValueKind.Array)
            {
                continue;
            }

            foreach (var entry in entries.EnumerateArray())
            {
                var name = ReadString(entry, "server_filename");
                var path = ReadString(entry, "path");
                if (name.Length == 0)
                {
                    continue;
                }

                if (ReadLong(entry, "isdir") == 1)
                {
                    if (path.Length > 0 && directories.Count < 80)
                    {
                        directories.Enqueue(path);
                    }

                    continue;
                }

                if (!VideoExtensions.Contains(Path.GetExtension(name)) || ReadLong(entry, "size") < 5 * 1024 * 1024)
                {
                    continue;
                }

                files.Add(new CloudShareFile
                {
                    Name = name,
                    Provider = "baidu",
                    Path = path.Length > 0 ? path[..(path.LastIndexOf('/') + 1)] : (directory ?? string.Empty),
                    Size = ReadLong(entry, "size"),
                    Fid = entry.TryGetProperty("fs_id", out var fsId)
                        ? (fsId.ValueKind == JsonValueKind.String ? fsId.GetString() ?? string.Empty : fsId.ToString())
                        : string.Empty,
                    Share = share,
                });
            }
        }

        return files.OrderBy(file => file.Path).ThenBy(file => file.Name).Take(100).ToList();
    }

    private static string GetFeature(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri))
        {
            throw new InvalidOperationException("百度网盘分享链接格式不正确。");
        }

        var segments = uri.AbsolutePath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        var index = Array.FindIndex(segments, segment => segment == "s");
        if (index < 0 || index + 1 >= segments.Length)
        {
            throw new InvalidOperationException("无法从百度网盘链接中取出分享 ID。");
        }

        var feature = Uri.UnescapeDataString(segments[index + 1]);
        if (feature.Length == 0 || feature[0] != '1')
        {
            throw new InvalidOperationException("这个百度网盘分享链接格式不受支持。");
        }

        return feature;
    }

    private sealed record ResponseBody(string Body, IReadOnlyList<string> SetCookies);

    private static async Task<ResponseBody> GetAsync(
        string url,
        string cookie,
        string userAgent,
        string referer,
        CancellationToken token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        AddHeaders(request, cookie, userAgent, referer);
        using var response = await Http.SendAsync(request, token);
        if ((int)response.StatusCode is >= 300 and < 400 &&
            response.Headers.Location is { } location)
        {
            var next = new Uri(new Uri(url), location);
            return await GetAsync(next.ToString(), cookie, userAgent, referer, token);
        }

        var body = await response.Content.ReadAsStringAsync(token);
        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"百度网盘 API 返回 HTTP {(int)response.StatusCode}：{Shorten(body)}");
        }

        return new ResponseBody(body, ReadSetCookies(response));
    }

    private static async Task<ResponseBody> PostFormAsync(
        string url,
        string cookie,
        string userAgent,
        string referer,
        Dictionary<string, string> form,
        CancellationToken token)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, url);
        request.Content = new StringContent(
            string.Join("&", form.Select(pair => Uri.EscapeDataString(pair.Key) + "=" + Uri.EscapeDataString(pair.Value))),
            Encoding.UTF8,
            "application/x-www-form-urlencoded");
        AddHeaders(request, cookie, userAgent, referer);
        using var response = await Http.SendAsync(request, token);
        var body = await response.Content.ReadAsStringAsync(token);
        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"百度网盘分享验证返回 HTTP {(int)response.StatusCode}。");
        }

        return new ResponseBody(body, ReadSetCookies(response));
    }

    private static void AddHeaders(HttpRequestMessage request, string cookie, string userAgent, string referer)
    {
        request.Headers.TryAddWithoutValidation("Cookie", cookie);
        request.Headers.TryAddWithoutValidation("User-Agent", userAgent);
        request.Headers.TryAddWithoutValidation("Referer", referer);
    }

    private static IReadOnlyList<string> ReadSetCookies(HttpResponseMessage response)
    {
        if (!response.Headers.TryGetValues("Set-Cookie", out var values))
        {
            return [];
        }

        return values
            .Select(value => value.Split(';', 2)[0].Trim())
            .Where(pair => pair.Length > 0)
            .ToList();
    }

    private static int ReadInt(JsonElement root, string name) => (int)ReadLong(root, name);

    private static long ReadLong(JsonElement root, string name)
    {
        if (!root.TryGetProperty(name, out var value))
        {
            return 0;
        }

        if (value.ValueKind == JsonValueKind.Number && value.TryGetInt64(out var number))
        {
            return number;
        }

        return value.ValueKind == JsonValueKind.String &&
               long.TryParse(value.GetString(), out var parsed)
            ? parsed
            : 0;
    }

    private static string ReadString(JsonElement item, string name) =>
        item.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? string.Empty
            : string.Empty;

    private static string Shorten(string text) => text.Length <= 160 ? text : text[..160] + "…";
}
