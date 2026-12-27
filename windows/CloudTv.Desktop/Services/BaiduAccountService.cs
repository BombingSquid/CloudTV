using System.Net;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

public sealed record BaiduPlaybackSource(string Url, string FileName, long Size, string FileId, bool ReusedExisting);

/// <summary>
/// Baidu share transfer + dlink lookup with the saved BDUSS/STOKEN cookie.
/// Transfer uses /share/transfer (same flow as BaiduPCS-Go); playback uses
/// /api/filemetas?dlink=1&amp;web=5 (without origin=dlna) and follows its 302
/// redirect to a signed baidupcs URL, which HttpRangeStream can read by Range.
/// </summary>
public static class BaiduAccountService
{
    private const string BrowserUa =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36";
    private const string CloudTvFolder = "/CloudTV";
    private static readonly HttpClient Http = new(
        new HttpClientHandler { AutomaticDecompression = DecompressionMethods.All, AllowAutoRedirect = false })
    {
        Timeout = TimeSpan.FromSeconds(45),
    };

    public static async Task<BaiduPlaybackSource> PreparePlaybackAsync(
        CloudShare share,
        CloudShareFile file,
        CancellationToken token = default)
    {
        if (share.Provider != "baidu" || file.Provider != "baidu")
        {
            throw new NotSupportedException("这个文件不是百度网盘分享。");
        }

        var session = CloudCredentialStore.Get("baidu")
                      ?? throw new InvalidOperationException("请先到「设置 → 网盘连接」扫码登录百度网盘。");
        if (string.IsNullOrWhiteSpace(file.Fid))
        {
            throw new InvalidOperationException("这条分享文件缺少百度 fs_id，请重新「查看文件」后再试。");
        }

        var feature = FeatureFromUrl(share.Url);
        var cookie = session.Cookie;
        var html = await GetTextAsync(
            "https://pan.baidu.com/s/" + Uri.EscapeDataString(feature),
            cookie, BrowserUa, "https://pan.baidu.com/disk/home", token);
        var bdstoken = Regex.Match(html, "\"bdstoken\"\\s*:\\s*\"([^\"]+)\"").Groups[1].Value;
        var shareUk = Regex.Match(html, "\"share_uk\"\\s*:\\s*\"?(\\d+)\"?").Groups[1].Value;
        var shareId = Regex.Match(html, "\"shareid\"\\s*:\\s*\"?(\\d+)\"?").Groups[1].Value;
        if (bdstoken.Length == 0 || shareUk.Length == 0 || shareId.Length == 0)
        {
            throw new InvalidOperationException("百度分享页没有返回有效 token，请重新登录试一下。");
        }

        if (!string.IsNullOrWhiteSpace(share.Password))
        {
            var verifyUrl =
                "https://pan.baidu.com/share/verify?shareid=" + Uri.EscapeDataString(shareId) +
                "&time=" + DateTimeOffset.UtcNow.ToUnixTimeMilliseconds() +
                "&clienttype=1&uk=" + Uri.EscapeDataString(shareUk);
            var verify = await SendFormAsync(verifyUrl, cookie, BrowserUa, "https://pan.baidu.com/s/" + feature,
                new Dictionary<string, string>
                {
                    ["pwd"] = share.Password,
                    ["vcode"] = "null",
                    ["vcode_str"] = "null",
                    ["bdstoken"] = bdstoken,
                }, token);
            using var verifyJson = JsonDocument.Parse(verify.Body);
            var errno = ReadInt(verifyJson.RootElement, "errno");
            if (errno != 0)
            {
                throw new InvalidOperationException(errno == -9 ? "百度网盘提取码错误。" : $"百度网盘分享验证失败（errno {errno}）。");
            }

            cookie += "; " + string.Join("; ", verify.SetCookies);
        }

        await EnsureCloudTvFolderAsync(cookie, token);
        var existing = await FindInCloudTvAsync(file.Name, cookie, token);
        var reused = existing is not null;
        var path = CloudTvFolder + "/" + file.Name;
        if (!reused)
        {
            var fsidList = "[" + file.Fid + "]";
            var query =
                "app_id=250528&channel=chunlei&clienttype=0&web=1&bdstoken=" + Uri.EscapeDataString(bdstoken) +
                "&from=" + Uri.EscapeDataString(shareUk) + "&shareid=" + Uri.EscapeDataString(shareId) +
                "&filename=" + Uri.EscapeDataString(file.Name) + "&item_num=1&fs_id=" +
                Uri.EscapeDataString(fsidList) + "&referer=" +
                Uri.EscapeDataString("https://pan.baidu.com/s/" + feature);
            var transfer = await SendFormAsync(
                "https://pan.baidu.com/share/transfer?" + query,
                cookie, BrowserUa, "https://pan.baidu.com/s/" + feature,
                new Dictionary<string, string> { ["fsidlist"] = fsidList, ["path"] = CloudTvFolder },
                token);
            using var transferJson = JsonDocument.Parse(transfer.Body);
            var errno = ReadInt(transferJson.RootElement, "errno");
            if (errno != 0)
            {
                var message = transferJson.RootElement.TryGetProperty("show_msg", out var msg) ? msg.GetString() : "";
                if (errno != 2)
                {
                    throw new InvalidOperationException($"百度网盘转存失败（errno {errno}）：{message}");
                }
            }

            // The response can include extra.list[0].to; otherwise the file is
            // already in /CloudTV. Give the listing a brief moment to update.
            if (await FindInCloudTvAsync(file.Name, cookie, token) is null)
            {
                await Task.Delay(800, token);
            }
        }

        var newId = await FindInCloudTvAsync(file.Name, cookie, token) ?? file.Fid;
        var dlink = await GetDlinkAsync(path, newId, cookie, token);
        return new BaiduPlaybackSource(dlink.Url, file.Name, dlink.Size, newId!, reused);
    }

    /// <summary>
    /// Resolve a file already in /CloudTV by its fs_id (history rows written
    /// before the share metadata was persisted).
    /// </summary>
    public static async Task<BaiduPlaybackSource> ResolveSavedFileAsync(
        string fileId,
        CancellationToken token = default)
    {
        if (string.IsNullOrWhiteSpace(fileId))
        {
            throw new ArgumentException("缺少百度网盘文件 fs_id。", nameof(fileId));
        }

        var session = CloudCredentialStore.Get("baidu")
                      ?? throw new InvalidOperationException("请先到「设置 → 网盘连接」扫码登录百度网盘。");
        var cookie = session.Cookie;
        var list = await GetTextAsync(
            "https://pan.baidu.com/rest/2.0/xpan/file?method=list&web=web&start=0&limit=100&dir=" +
            Uri.EscapeDataString(CloudTvFolder), cookie, BrowserUa, "https://pan.baidu.com/disk/main", token);
        using var document = JsonDocument.Parse(list);
        if (ReadInt(document.RootElement, "errno") == 0 &&
            document.RootElement.TryGetProperty("list", out var entries) &&
            entries.ValueKind == JsonValueKind.Array)
        {
            foreach (var entry in entries.EnumerateArray())
            {
                var id = entry.TryGetProperty("fs_id", out var fsIdElement) ? fsIdElement.ToString() : string.Empty;
                if (!string.Equals(id, fileId, StringComparison.Ordinal))
                {
                    continue;
                }

                var name = entry.TryGetProperty("server_filename", out var nameElement)
                    ? nameElement.GetString() ?? string.Empty
                    : string.Empty;
                var path = entry.TryGetProperty("path", out var pathElement) ? pathElement.GetString() : null;
                if (string.IsNullOrWhiteSpace(path))
                {
                    path = CloudTvFolder + "/" + name;
                }

                var size = ReadLong(entry, "size");
                var dlink = await GetDlinkAsync(path!, fileId, cookie, token);
                return new BaiduPlaybackSource(
                    dlink.Url,
                    string.IsNullOrWhiteSpace(name) ? fileId : name,
                    dlink.Size > 0 ? dlink.Size : size,
                    fileId,
                    true);
            }
        }

        throw new InvalidOperationException("百度网盘 CloudTV 中找不到这条历史记录对应的文件，请重新选择片源。");
    }

    private static async Task<string?> FindInCloudTvAsync(string name, string cookie, CancellationToken token)
    {
        var list = await GetTextAsync(
            "https://pan.baidu.com/rest/2.0/xpan/file?method=list&web=web&start=0&limit=100&dir=" +
            Uri.EscapeDataString(CloudTvFolder), cookie, BrowserUa, "https://pan.baidu.com/disk/main", token);
        using var document = JsonDocument.Parse(list);
        if (ReadInt(document.RootElement, "errno") != 0 ||
            !document.RootElement.TryGetProperty("list", out var entries) ||
            entries.ValueKind != JsonValueKind.Array)
        {
            return null;
        }

        foreach (var entry in entries.EnumerateArray())
        {
            if (entry.TryGetProperty("server_filename", out var nameElement) &&
                nameElement.GetString() == name)
            {
                return entry.TryGetProperty("fs_id", out var fsId) ? fsId.ToString() : string.Empty;
            }
        }

        return null;
    }

    private static async Task EnsureCloudTvFolderAsync(string cookie, CancellationToken token)
    {
        var list = await GetTextAsync(
            "https://pan.baidu.com/rest/2.0/xpan/file?method=list&web=web&start=0&limit=100&dir=%2F",
            cookie, BrowserUa, "https://pan.baidu.com/disk/main", token);
        using var document = JsonDocument.Parse(list);
        if (document.RootElement.TryGetProperty("list", out var entries) &&
            entries.ValueKind == JsonValueKind.Array)
        {
            foreach (var entry in entries.EnumerateArray())
            {
                if (entry.TryGetProperty("server_filename", out var name) &&
                    name.GetString() == CloudTvFolder.TrimStart('/') &&
                    ReadLong(entry, "isdir") == 1)
                {
                    return;
                }
            }
        }

        var template = await GetTextAsync(
            "https://pan.baidu.com/api/gettemplatevariable?fields=%5B%22bdstoken%22%5D&clienttype=0&app_id=250528&web=1",
            cookie, BrowserUa, "https://pan.baidu.com/disk/main", token);
        using var templateJson = JsonDocument.Parse(template);
        var bdstoken = templateJson.RootElement.TryGetProperty("result", out var result) &&
                       result.TryGetProperty("bdstoken", out var tokenElement)
            ? tokenElement.GetString() ?? string.Empty
            : string.Empty;
        var create = await SendFormAsync(
            "https://pan.baidu.com/api/create?a=commit&bdstoken=" + Uri.EscapeDataString(bdstoken) +
            "&channel=chunlei&web=1&app_id=250528",
            cookie, BrowserUa, "https://pan.baidu.com/disk/main",
            new Dictionary<string, string>
            {
                ["path"] = CloudTvFolder,
                ["isdir"] = "1",
                ["rtype"] = "3",
                ["size"] = "0",
            }, token);
        using var createJson = JsonDocument.Parse(create.Body);
        if (ReadInt(createJson.RootElement, "errno") != 0)
        {
            throw new InvalidOperationException("百度网盘没有可用的 /CloudTV 目标目录，且自动创建失败。");
        }
    }

    private static async Task<(string Url, long Size)> GetDlinkAsync(
        string path, string fsId, string cookie, CancellationToken token)
    {
        // The regular /api/filemetas dlink returns 403 for transferred videos
        // (hitcode:119). OpenList's "crack_video" path /api/mediainfo with
        // type=VideoURL works and its dlink redirects to a playable 206 source.
        var mediaUrl =
            "https://pan.baidu.com/api/mediainfo?type=VideoURL&path=" + Uri.EscapeDataString(path) +
            "&fs_id=" + Uri.EscapeDataString(fsId) +
            "&devuid=0%251&clienttype=1&channel=android_15_25010PN30C_bd-netdisk_1523a" +
            "&nom3u8=1&dlink=1&media=1&origin=dlna";
        var mediaBody = await GetTextAsync(mediaUrl, cookie, BrowserUa, "https://pan.baidu.com/disk/main", token);
        using (var mediaJson = JsonDocument.Parse(mediaBody))
        {
            if (ReadInt(mediaJson.RootElement, "errno") == 0 &&
                mediaJson.RootElement.TryGetProperty("info", out var mediaInfo) &&
                mediaInfo.TryGetProperty("dlink", out var mediaDlink) &&
                mediaDlink.ValueKind == JsonValueKind.String &&
                !string.IsNullOrWhiteSpace(mediaDlink.GetString()))
            {
                return (await ResolveRedirectAsync(mediaDlink.GetString()!, cookie, token), ReadLong(mediaInfo, "size"));
            }
        }

        var target = Uri.EscapeDataString("[\"" + path.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"]");
        var body = await GetTextAsync(
            "https://pan.baidu.com/api/filemetas?target=" + target + "&dlink=1&web=5",
            cookie, BrowserUa, "https://pan.baidu.com/disk/main", token);
        using var document = JsonDocument.Parse(body);
        if (ReadInt(document.RootElement, "errno") != 0 ||
            !document.RootElement.TryGetProperty("info", out var info) ||
            info.ValueKind != JsonValueKind.Array || info.GetArrayLength() == 0)
        {
            throw new InvalidOperationException("百度网盘没有返回下载地址。");
        }

        var first = info[0];
        var dlink = first.TryGetProperty("dlink", out var dlinkElement) ? dlinkElement.GetString() : null;
        if (string.IsNullOrWhiteSpace(dlink))
        {
            throw new InvalidOperationException("百度网盘下载地址为空。");
        }

        // Baidu's dlink answers with a 302 to a signed baidupcs URL. It may
        // reject a Range request on the first hop, so resolve the redirect
        // without a Range header before handing the signed URL to mpv's range
        // reader via HttpRangeStream.
        var signedUrl = await ResolveRedirectAsync(dlink, cookie, token);
        return (signedUrl, ReadLong(first, "size"));
    }

    private static async Task<string> ResolveRedirectAsync(string url, string cookie, CancellationToken token)
    {
        for (var hop = 0; hop < 5; hop++)
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            AddHeaders(request, cookie, "netdisk", "https://pan.baidu.com/");
            using var response = await Http.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token);
            if ((int)response.StatusCode is >= 300 and < 400 && response.Headers.Location is { } location)
            {
                url = new Uri(new Uri(url), location).ToString();
                continue;
            }

            if (!response.IsSuccessStatusCode)
            {
                throw new InvalidOperationException($"百度网盘下载地址返回 HTTP {(int)response.StatusCode}。");
            }

            return url;
        }

        throw new InvalidOperationException("百度网盘下载地址重定向次数过多。");
    }

    private sealed record ResponseBody(string Body, IReadOnlyList<string> SetCookies);

    private static async Task<string> GetTextAsync(
        string url, string cookie, string userAgent, string referer, CancellationToken token)
    {
        for (var hop = 0; hop < 6; hop++)
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            AddHeaders(request, cookie, userAgent, referer);
            using var response = await Http.SendAsync(request, token);
            if ((int)response.StatusCode is >= 300 and < 400 && response.Headers.Location is { } location)
            {
                url = new Uri(new Uri(url), location).ToString();
                continue;
            }

            var body = await response.Content.ReadAsStringAsync(token);
            if (!response.IsSuccessStatusCode)
            {
                throw new InvalidOperationException($"百度网盘 API 返回 HTTP {(int)response.StatusCode}。");
            }

            return body;
        }

        throw new InvalidOperationException("百度网盘登录页重定向次数过多。");
    }

    private static async Task<ResponseBody> SendFormAsync(
        string url, string cookie, string userAgent, string referer,
        Dictionary<string, string> form, CancellationToken token)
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
            throw new InvalidOperationException($"百度网盘 API 返回 HTTP {(int)response.StatusCode}。");
        }

        var setCookies = response.Headers.TryGetValues("Set-Cookie", out var values)
            ? values.Select(value => value.Split(';', 2)[0].Trim()).Where(value => value.Length > 0).ToList()
            : [];
        return new ResponseBody(body, setCookies);
    }

    private static void AddHeaders(HttpRequestMessage request, string cookie, string userAgent, string referer)
    {
        request.Headers.TryAddWithoutValidation("Cookie", cookie);
        request.Headers.TryAddWithoutValidation("User-Agent", userAgent);
        request.Headers.TryAddWithoutValidation("Referer", referer);
    }

    private static string FeatureFromUrl(string url)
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

        return Uri.UnescapeDataString(segments[index + 1]);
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

        return value.ValueKind == JsonValueKind.String && long.TryParse(value.GetString(), out var parsed)
            ? parsed
            : 0;
    }
}
