using System.Diagnostics;
using System.Text;
using System.Text.Json;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Runs the bundled PanSou Windows sidecar (same pinned upstream revision and
/// patches as the Android build) to find public share links for Quark / Baidu.
/// This is share discovery only: resolving a share into account files,
/// transfer and in-app playback are not implemented here.
/// </summary>
public static class PanSouShareService
{
    private static readonly SemaphoreSlim Gate = new(1, 1);
    private static readonly HttpClient PublicWebHttp = new(
        new HttpClientHandler { AutomaticDecompression = System.Net.DecompressionMethods.All })
    {
        Timeout = TimeSpan.FromSeconds(30),
    };

    public static bool AnyShareSearchEnabled(AppSettings settings) =>
        settings.SearchQuarkShares || settings.SearchBaiduShares;

    public static async Task<IReadOnlyList<CloudShare>> SearchAsync(
        MediaItem item,
        AppSettings settings,
        string storageRoot,
        CancellationToken token = default)
    {
        var enabled = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        if (settings.SearchQuarkShares) enabled.Add("quark");
        if (settings.SearchBaiduShares) enabled.Add("baidu");
        if (enabled.Count == 0)
        {
            return [];
        }

        var keyword = !string.IsNullOrWhiteSpace(item.Title) ? item.Title.Trim() : item.OriginalTitle.Trim();
        if (keyword.Length == 0)
        {
            return [];
        }

        var all = new List<CloudShare>(await SearchRawAsync(keyword, storageRoot, token));
        if (settings.SearchBaiduShares)
        {
            // The local plugin bundle rarely returns Baidu links. The public
            // PanSou web API (same project, so.252035.xyz) returns much better
            // Baidu coverage; merge it and let the URL/provider caps dedupe.
            try
            {
                all.AddRange(await SearchPublicBaiduAsync(keyword, token));
            }
            catch (Exception ex)
            {
                App.Log("PanSou public Baidu search failed: " + ex.Message);
            }
        }

        var perProvider = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        var result = new List<CloudShare>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var share in all)
        {
            if (!enabled.Contains(share.Provider) || !seen.Add(share.Url))
            {
                continue;
            }

            perProvider.TryGetValue(share.Provider, out var count);
            var cap = share.Provider == "quark" ? 5 : 3;
            if (count >= cap)
            {
                continue;
            }

            perProvider[share.Provider] = count + 1;
            result.Add(share);
            if (result.Count >= 11)
            {
                break;
            }
        }

        return result;
    }

    private static async Task<IReadOnlyList<CloudShare>> SearchPublicBaiduAsync(
        string keyword, CancellationToken token)
    {
        using var response = await PublicWebHttp.GetAsync(
            "https://so.252035.xyz/api/search?kw=" + Uri.EscapeDataString(keyword) + "&cloud_types=baidu",
            token);
        response.EnsureSuccessStatusCode();
        using var document = JsonDocument.Parse(await response.Content.ReadAsStringAsync(token));
        if (!document.RootElement.TryGetProperty("data", out var data) ||
            !data.TryGetProperty("merged_by_type", out var merged) ||
            !merged.TryGetProperty("baidu", out var entries) ||
            entries.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var shares = new List<CloudShare>();
        foreach (var entry in entries.EnumerateArray())
        {
            var url = ReadString(entry, "url");
            if (string.IsNullOrWhiteSpace(url) ||
                !Uri.TryCreate(url, UriKind.Absolute, out var uri) ||
                uri.Host is not ("pan.baidu.com" or "yun.baidu.com"))
            {
                continue;
            }

            shares.Add(new CloudShare
            {
                Provider = "baidu",
                Url = url,
                Password = ReadString(entry, "password") ?? string.Empty,
                Note = (ReadString(entry, "note") ?? string.Empty).Trim(),
                Source = (ReadString(entry, "source") ?? string.Empty).Trim(),
            });
        }

        return shares;
    }

    private static async Task<IReadOnlyList<CloudShare>> SearchRawAsync(
        string keyword,
        string storageRoot,
        CancellationToken token)
    {
        var exe = Path.Combine(AppContext.BaseDirectory, "Assets", "pansou", "pansou.exe");
        if (!File.Exists(exe))
        {
            throw new FileNotFoundException("找不到内置的 PanSou 搜索组件。", exe);
        }

        var cacheDirectory = Path.Combine(storageRoot, "pansou-cache");
        Directory.CreateDirectory(cacheDirectory);

        await Gate.WaitAsync(token);
        try
        {
            var startInfo = new ProcessStartInfo
            {
                FileName = exe,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
                WorkingDirectory = Path.GetDirectoryName(exe)!,
            };
            startInfo.ArgumentList.Add("search");
            startInfo.ArgumentList.Add(cacheDirectory);
            startInfo.ArgumentList.Add(keyword);

            using var process = Process.Start(startInfo)
                                ?? throw new InvalidOperationException("PanSou 搜索进程没有启动。");
            ChildProcessJob.Attach(process);
            var stdoutTask = process.StandardOutput.ReadToEndAsync(token);
            var stderrTask = process.StandardError.ReadToEndAsync(token);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
            timeout.CancelAfter(TimeSpan.FromSeconds(36));
            try
            {
                await process.WaitForExitAsync(timeout.Token);
            }
            catch (OperationCanceledException)
            {
                try { process.Kill(entireProcessTree: true); } catch { }
                if (token.IsCancellationRequested)
                {
                    throw;
                }

                throw new TimeoutException("PanSou 网盘分享搜索超时，请稍后再试。");
            }

            var stdout = await stdoutTask;
            var stderr = await stderrTask;
            if (process.ExitCode != 0)
            {
                throw new InvalidOperationException($"PanSou 搜索失败（exit {process.ExitCode}）：{stderr.Trim()}");
            }

            var jsonLine = stdout
                .Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                .LastOrDefault(line => line.StartsWith('{'));
            if (jsonLine is null)
            {
                throw new InvalidOperationException("PanSou 没有返回可解析的搜索结果。");
            }

            return Parse(jsonLine);
        }
        finally
        {
            Gate.Release();
        }
    }

    private static List<CloudShare> Parse(string json)
    {
        var shares = new List<CloudShare>();
        using var document = JsonDocument.Parse(json);
        if (!document.RootElement.TryGetProperty("merged_by_type", out var merged) ||
            merged.ValueKind != JsonValueKind.Object)
        {
            return shares;
        }

        foreach (var typeProperty in merged.EnumerateObject())
        {
            var provider = typeProperty.Name.ToLowerInvariant();
            if (provider is not ("quark" or "baidu") ||
                typeProperty.Value.ValueKind != JsonValueKind.Array)
            {
                continue;
            }

            foreach (var entry in typeProperty.Value.EnumerateArray())
            {
                if (entry.ValueKind != JsonValueKind.Object)
                {
                    continue;
                }

                var url = ReadString(entry, "url") ?? string.Empty;
                if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) ||
                    uri.Scheme != Uri.UriSchemeHttps && uri.Scheme != Uri.UriSchemeHttp)
                {
                    continue;
                }

                shares.Add(new CloudShare
                {
                    Provider = provider,
                    Url = url,
                    Password = ReadString(entry, "password") ?? string.Empty,
                    Note = (ReadString(entry, "note") ?? string.Empty).Trim(),
                    Source = (ReadString(entry, "source") ?? string.Empty).Trim(),
                });
            }
        }

        return shares;
    }

    private static string? ReadString(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
            ? value.GetString()
            : null;
}
