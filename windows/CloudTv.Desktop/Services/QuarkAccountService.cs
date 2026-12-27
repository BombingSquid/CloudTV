using System.Net.Http;
using System.Text;
using System.Text.Json;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

public sealed record QuarkPlaybackSource(
    string Url,
    string FileName,
    string HeaderFields,
    string FileId,
    bool ReusedExisting,
    long Size = 0);

/// <summary>
/// Quark account APIs using the locally saved WebView2 session cookie. The
/// flow matches the Android client's cloud.py: find/create TVCloud/&lt;shareId&gt;,
/// copy the selected shared file, then request a download URL for mpv.
/// </summary>
public static class QuarkAccountService
{
    public const string UserAgent =
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) " +
        "quark-cloud-drive/2.5.20 Chrome/100.0.4896.160 Electron/18.3.5.4-b478491100 Safari/537.36 Channel/pckk_other_ch";

    private const string DriveBase = "https://drive-pc.quark.cn/1/clouddrive/";
    private const string ShareBase = "https://drive.quark.cn/1/clouddrive/";
    private static readonly HttpClient Http = CreateClient();

    private static HttpClient CreateClient() =>
        new(new HttpClientHandler { AutomaticDecompression = System.Net.DecompressionMethods.All })
        {
            Timeout = TimeSpan.FromSeconds(45),
        };

    public static async Task<QuarkPlaybackSource> PreparePlaybackAsync(
        CloudShare share,
        CloudShareFile file,
        CancellationToken token = default)
    {
        if (share.Provider != "quark" || file.Provider != "quark")
        {
            throw new NotSupportedException("目前只接入了夸克网盘的转存与播放。");
        }

        var session = CloudCredentialStore.Get("quark")
                      ?? throw new InvalidOperationException("请先到「设置 → 网盘连接」扫码登录夸克网盘。");
        var cookie = session.Cookie;
        if (string.IsNullOrWhiteSpace(file.Fid) || string.IsNullOrWhiteSpace(file.FidToken))
        {
            throw new InvalidOperationException("这条分享文件缺少夸克文件标识，请重新「查看文件」后再试。");
        }

        var shareId = GetShareId(share.Url);
        var tvCloudId = await FindOrCreateFolderAsync("0", "TVCloud", cookie, token);
        var destinationId = await FindOrCreateFolderAsync(tvCloudId, shareId, cookie, token);
        var targetId = await FindFileAsync(destinationId, file.Name, file.Size, cookie, token);
        var reused = targetId is not null;

        if (targetId is null)
        {
            var stoken = await GetShareTokenAsync(shareId, share.Password, cookie, token);
            // share_fid_token is bound to the stoken it was requested with.
            // The token saved during the earlier file listing belongs to a
            // different stoken, so Quark rejects it with 41020 "转存文件token
            // 校验异常". Re-read the file token with the stoken we are about
            // to send to sharepage/save.
            var fidToken = await GetFreshShareFileTokenAsync(shareId, stoken, file, cookie, token)
                          ?? throw new InvalidOperationException("夸克分享文件 token 已失效，请返回并重新「查看文件」后再试。");
            var saveBody = new
            {
                fid_list = new[] { file.Fid },
                fid_token_list = new[] { fidToken },
                to_pdir_fid = destinationId,
                pwd_id = shareId,
                stoken,
                pdir_fid = file.ParentId,
                scene = "link",
            };
            using var save = await SendAsync(
                HttpMethod.Post, ShareBase + "share/sharepage/save?pr=ucpro&fr=pc", cookie, saveBody, token);
            targetId = FirstString(save.RootElement, "data", "save_as", "save_as_top_fids")
                        ?? FirstString(save.RootElement, "data", "save_as_top_fids");
            var taskId = TryString(save.RootElement, "data", "task_id");
            if (targetId is null && !string.IsNullOrEmpty(taskId))
            {
                for (var retry = 0; retry < 18 && targetId is null; retry++)
                {
                    await Task.Delay(1000, token);
                    using var task = await SendAsync(
                        HttpMethod.Get,
                        ShareBase + "task?task_id=" + Uri.EscapeDataString(taskId) +
                        "&retry_index=" + retry + "&pr=ucpro&fr=pc",
                        cookie,
                        null,
                        token);
                    targetId = FirstString(task.RootElement, "data", "save_as", "save_as_top_fids");
                }
            }

            if (targetId is null)
            {
                await Task.Delay(800, token);
                targetId = await FindFileAsync(destinationId, file.Name, file.Size, cookie, token);
            }
        }

        if (targetId is null)
        {
            throw new InvalidOperationException("夸克网盘没有确认转存完成，请稍后在网盘 TVCloud 文件夹里查看。");
        }

        using var download = await SendAsync(
            HttpMethod.Post, DriveBase + "file/download?pr=ucpro&fr=pc", cookie, new { fids = new[] { targetId } }, token);
        if (!TryReadDownload(download.RootElement, out var url, out _, out var downloadedSize) ||
            string.IsNullOrWhiteSpace(url))
        {
            throw new InvalidOperationException("夸克网盘没有返回播放地址。");
        }

        return new QuarkPlaybackSource(
            url,
            file.Name,
            "Referer: https://pan.quark.cn/, Cookie: " + cookie,
            targetId!,
            reused,
            downloadedSize > 0 ? downloadedSize : file.Size);
    }

    /// <summary>
    /// Resolve a file that is already in this account's TVCloud (used by history
    /// resume for rows written before the share metadata was persisted).
    /// </summary>
    public static async Task<QuarkPlaybackSource> ResolveSavedFileAsync(
        string fileId,
        CancellationToken token = default)
    {
        if (string.IsNullOrWhiteSpace(fileId))
        {
            throw new ArgumentException("缺少夸克网盘文件 ID。", nameof(fileId));
        }

        var session = CloudCredentialStore.Get("quark")
                      ?? throw new InvalidOperationException("请先到「设置 → 网盘连接」扫码登录夸克网盘。");
        var cookie = session.Cookie;
        using var download = await SendAsync(
            HttpMethod.Post, DriveBase + "file/download?pr=ucpro&fr=pc", cookie, new { fids = new[] { fileId } }, token);
        if (!TryReadDownload(download.RootElement, out var url, out var fileName, out var size) ||
            string.IsNullOrWhiteSpace(url))
        {
            throw new InvalidOperationException("夸克网盘没有返回这个已转存文件的播放地址。");
        }

        return new QuarkPlaybackSource(
            url,
            string.IsNullOrWhiteSpace(fileName) ? fileId : fileName,
            "Referer: https://pan.quark.cn/, Cookie: " + cookie,
            fileId,
            true,
            size);
    }

    private static bool TryReadDownload(JsonElement root, out string url, out string fileName, out long size)
    {
        url = string.Empty;
        fileName = string.Empty;
        size = 0;
        if (!root.TryGetProperty("data", out var data) ||
            data.ValueKind != JsonValueKind.Array ||
            data.GetArrayLength() == 0)
        {
            return false;
        }

        var first = data[0];
        url = ReadString(first, "download_url");
        fileName = ReadString(first, "file_name");
        if (first.TryGetProperty("size", out var sizeElement))
        {
            if (sizeElement.ValueKind == JsonValueKind.Number && sizeElement.TryGetInt64(out var parsed))
            {
                size = parsed;
            }
            else if (sizeElement.ValueKind == JsonValueKind.String &&
                     long.TryParse(sizeElement.GetString(), out var parsedText))
            {
                size = parsedText;
            }
        }

        return url.Length > 0;
    }

    private static async Task<string?> GetFreshShareFileTokenAsync(
        string shareId,
        string stoken,
        CloudShareFile file,
        string cookie,
        CancellationToken token)
    {
        for (var page = 1; page <= 10; page++)
        {
            var url = ShareBase + "share/sharepage/detail?pr=ucpro&fr=pc" +
                      "&pwd_id=" + Uri.EscapeDataString(shareId) +
                      "&stoken=" + Uri.EscapeDataString(stoken) +
                      "&pdir_fid=" + Uri.EscapeDataString(file.ParentId) +
                      "&force=0&_page=" + page + "&_size=100";
            using var detail = await SendAsync(HttpMethod.Get, url, cookie, null, token);
            if (!detail.RootElement.TryGetProperty("data", out var data) ||
                !data.TryGetProperty("list", out var list) ||
                list.ValueKind != JsonValueKind.Array)
            {
                return null;
            }

            var count = 0;
            foreach (var item in list.EnumerateArray())
            {
                count++;
                if (!string.Equals(ReadString(item, "fid"), file.Fid, StringComparison.Ordinal))
                {
                    continue;
                }

                var fresh = ReadString(item, "share_fid_token");
                return string.IsNullOrWhiteSpace(fresh) ? null : fresh;
            }

            if (count < 100)
            {
                return null;
            }
        }

        return null;
    }

    private static string GetShareId(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri))
        {
            throw new InvalidOperationException("分享链接格式不正确。");
        }

        var segments = uri.AbsolutePath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        var index = Array.FindIndex(segments, segment => segment == "s");
        if (index < 0 || index + 1 >= segments.Length)
        {
            throw new InvalidOperationException("无法从夸克分享链接中取出分享 ID。");
        }

        return Uri.UnescapeDataString(segments[index + 1]);
    }

    private static async Task<string> GetShareTokenAsync(
        string shareId,
        string password,
        string cookie,
        CancellationToken token)
    {
        using var document = await SendAsync(
            HttpMethod.Post,
            ShareBase + "share/sharepage/token?pr=ucpro&fr=pc",
            cookie,
            new { pwd_id = shareId, passcode = password },
            token);
        return TryString(document.RootElement, "data", "stoken")
               ?? throw new InvalidOperationException("夸克网盘没有返回分享 token（分享可能已失效）。");
    }

    private static async Task<string> FindOrCreateFolderAsync(
        string parentId,
        string name,
        string cookie,
        CancellationToken token)
    {
        var items = await ListAsync(parentId, cookie, token);
        foreach (var item in items)
        {
            if (item.IsFolder && item.Name == name && !string.IsNullOrWhiteSpace(item.Fid))
            {
                return item.Fid;
            }
        }

        using var created = await SendAsync(
            HttpMethod.Post,
            DriveBase + "file?pr=ucpro&fr=pc",
            cookie,
            new { pdir_fid = parentId, file_name = name, dir_path = "", dir_init_lock = false },
            token);
        return TryString(created.RootElement, "data", "fid")
               ?? throw new InvalidOperationException("夸克网盘没有返回新建文件夹的 ID。");
    }

    private static async Task<string?> FindFileAsync(
        string parentId,
        string fileName,
        long size,
        string cookie,
        CancellationToken token)
    {
        var items = await ListAsync(parentId, cookie, token);
        foreach (var item in items)
        {
            if (item.IsFolder || item.Name != fileName)
            {
                continue;
            }

            if (size <= 0 || item.Size < 0 || item.Size == size)
            {
                return item.Fid;
            }
        }

        return null;
    }

    private sealed record QuarkItem(string Fid, string Name, long Size, bool IsFolder);

    private static async Task<List<QuarkItem>> ListAsync(string parentId, string cookie, CancellationToken token)
    {
        using var document = await SendAsync(
            HttpMethod.Get,
            DriveBase + "file/sort?pdir_fid=" + Uri.EscapeDataString(parentId) +
            "&_page=1&_size=200&pr=ucpro&fr=pc",
            cookie,
            null,
            token);
        if (!document.RootElement.TryGetProperty("data", out var data) ||
            !data.TryGetProperty("list", out var list) ||
            list.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var items = new List<QuarkItem>();
        foreach (var item in list.EnumerateArray())
        {
            var size = item.TryGetProperty("size", out var sizeElement) && sizeElement.TryGetInt64(out var parsedSize)
                ? parsedSize
                : -1;
            items.Add(new QuarkItem(ReadString(item, "fid"), ReadString(item, "file_name"), size, IsFolder(item)));
        }

        return items;
    }

    private static async Task<JsonDocument> SendAsync(
        HttpMethod method,
        string url,
        string cookie,
        object? body,
        CancellationToken token)
    {
        using var request = new HttpRequestMessage(method, url);
        if (body is not null)
        {
            request.Content = new StringContent(JsonSerializer.Serialize(body), Encoding.UTF8, "application/json");
        }

        request.Headers.TryAddWithoutValidation("Referer", "https://pan.quark.cn/");
        request.Headers.TryAddWithoutValidation("User-Agent", UserAgent);
        request.Headers.TryAddWithoutValidation("Cookie", cookie);
        request.Headers.Accept.ParseAdd("application/json");
        using var response = await Http.SendAsync(request, token);
        var text = await response.Content.ReadAsStringAsync(token);
        if (!response.IsSuccessStatusCode)
        {
            throw new InvalidOperationException($"夸克网盘 API 返回 HTTP {(int)response.StatusCode}：{Shorten(text)}");
        }

        var document = JsonDocument.Parse(text);
        if (document.RootElement.TryGetProperty("code", out var codeElement) &&
            codeElement.ValueKind == JsonValueKind.Number &&
            codeElement.GetInt32() != 0)
        {
            var message = TryString(document.RootElement, "message") ?? "未知错误";
            document.Dispose();
            throw new InvalidOperationException($"夸克网盘：{message}");
        }

        return document;
    }

    private static bool IsFolder(JsonElement item) =>
        item.TryGetProperty("dir", out var dir) && dir.ValueKind == JsonValueKind.True;

    private static string ReadString(JsonElement item, string name) =>
        item.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString() ?? string.Empty
            : string.Empty;

    private static string? TryString(JsonElement root, params string[] path)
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

    private static string? FirstString(JsonElement root, params string[] path)
    {
        var current = root;
        for (var index = 0; index < path.Length; index++)
        {
            var segment = path[index];
            if (current.ValueKind == JsonValueKind.Array)
            {
                if (current.GetArrayLength() == 0)
                {
                    return null;
                }

                current = current[0];
            }

            if (current.ValueKind != JsonValueKind.Object || !current.TryGetProperty(segment, out current))
            {
                return null;
            }
        }

        if (current.ValueKind == JsonValueKind.Array && current.GetArrayLength() > 0)
        {
            current = current[0];
        }

        return current.ValueKind == JsonValueKind.String ? current.GetString() : null;
    }

    private static string Shorten(string text) => text.Length <= 200 ? text : text[..200] + "…";
}
