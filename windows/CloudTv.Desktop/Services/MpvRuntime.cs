using System.IO.Compression;

namespace CloudTv.Desktop.Services;

/// <summary>
/// mpv.exe is too large for git (117 MB), so the repo carries a compressed
/// 49 MB runtime zip that is extracted into the per-user app data directory on
/// first playback. This keeps the source checkout pushable to GitHub.
/// </summary>
public static class MpvRuntime
{
    private static readonly SemaphoreSlim Gate = new(1, 1);

    public static async Task<string> EnsureAsync(string storageRoot, CancellationToken token = default)
    {
        var target = Path.Combine(storageRoot, "mpv");
        var exe = Path.Combine(target, "mpv.exe");
        if (File.Exists(exe) && new FileInfo(exe).Length > 1_000_000)
        {
            return exe;
        }

        var zip = Path.Combine(AppContext.BaseDirectory, "Assets", "mpv", "mpv-runtime.zip");
        if (!File.Exists(zip))
        {
            throw new FileNotFoundException("找不到内置的 mpv 运行时（Assets/mpv/mpv-runtime.zip）。", zip);
        }

        await Gate.WaitAsync(token);
        try
        {
            if (File.Exists(exe) && new FileInfo(exe).Length > 1_000_000)
            {
                return exe;
            }

            Directory.CreateDirectory(target);
            await Task.Run(() => ZipFile.ExtractToDirectory(zip, target, overwriteFiles: true), token);
            if (!File.Exists(exe))
            {
                throw new InvalidOperationException("mpv 运行时解压后缺少 mpv.exe。");
            }

            return exe;
        }
        finally
        {
            Gate.Release();
        }
    }
}
