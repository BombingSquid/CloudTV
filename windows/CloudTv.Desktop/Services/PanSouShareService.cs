using System.Diagnostics;
using System.Text;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

public static class PanSouShareService
{
    private static readonly SemaphoreSlim Gate = new(1, 1);

    public static bool AnyShareSearchEnabled(AppSettings settings) => settings.SearchQuarkShares;

    public static async Task<IReadOnlyList<CloudShare>> SearchAsync(
        MediaItem item, AppSettings settings, string storageRoot, CancellationToken token = default)
    {
        var keyword = string.IsNullOrWhiteSpace(item.Title) ? item.OriginalTitle.Trim() : item.Title.Trim();
        if (!settings.SearchQuarkShares || keyword.Length == 0)
        {
            return [];
        }

        return await SearchRawAsync(keyword, storageRoot, token);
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
            var stdoutTask = process.StandardOutput.ReadToEndAsync();
            var stderrTask = process.StandardError.BaseStream.CopyToAsync(Stream.Null);
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
            timeout.CancelAfter(TimeSpan.FromSeconds(25));
            try
            {
                await process.WaitForExitAsync(timeout.Token);
            }
            catch (OperationCanceledException)
            {
                try
                {
                    process.Kill(entireProcessTree: true);
                    await process.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(3));
                    await Task.WhenAll(stdoutTask, stderrTask);
                }
                catch (Exception ex)
                {
                    App.Log("PanSou shutdown: " + ex.GetType().Name);
                }
                if (token.IsCancellationRequested)
                {
                    throw;
                }

                throw new TimeoutException("PanSou 网盘分享搜索超时，请稍后再试。");
            }

            token.ThrowIfCancellationRequested();
            var stdout = await stdoutTask;
            await stderrTask;
            if (process.ExitCode != 0)
            {
                throw new InvalidOperationException($"PanSou 搜索失败（退出代码 {process.ExitCode}）。");
            }

            var jsonLine = stdout
                .Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                .LastOrDefault(line => line.StartsWith('{'));
            if (jsonLine is null)
            {
                throw new InvalidOperationException("PanSou 没有返回可解析的搜索结果。");
            }

            return CloudShare.ParseSearchResults(jsonLine);
        }
        finally
        {
            Gate.Release();
        }
    }
}
