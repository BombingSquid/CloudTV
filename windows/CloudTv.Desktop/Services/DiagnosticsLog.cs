using System.Collections.Concurrent;
using System.Text;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Replaces synchronous File.AppendAllText from every UI/network thread with a
/// single background writer. Logs go to &lt;storage&gt;/logs/cloudtv-*.log,
/// fall back to %TEMP%\CloudTV\logs if that directory is unavailable, and are
/// cheap to call from hot paths (Range reads, torrent reports).
/// </summary>
internal static class DiagnosticsLog
{
    private const long MaxFileBytes = 8 * 1024 * 1024;
    private const int MaxQueuedLines = 20000;

    private static readonly ConcurrentQueue<string> Queue = new();
    private static readonly SemaphoreSlim Signal = new(0);
    private static readonly object Gate = new();
    private static volatile string _directory = DefaultDirectory();
    private static int _started;
    private static int _dropped;

    public static void SetDirectory(string directory)
    {
        if (string.IsNullOrWhiteSpace(directory))
        {
            return;
        }

        _directory = directory;
        Prune(directory);
    }

    public static void Write(string message)
    {
        if (Volatile.Read(ref _started) == 0 && Interlocked.Exchange(ref _started, 1) == 0)
        {
            Task.Run(WriteLoopAsync);
        }

        if (Queue.Count >= MaxQueuedLines)
        {
            Interlocked.Increment(ref _dropped);
            return;
        }

        Queue.Enqueue($"[{DateTime.Now:HH:mm:ss.fff}] {message}{Environment.NewLine}");
        try
        {
            Signal.Release();
        }
        catch (SemaphoreFullException)
        {
        }
    }

    public static async Task FlushAsync(TimeSpan timeout)
    {
        var deadline = DateTime.UtcNow + timeout;
        while (DateTime.UtcNow < deadline)
        {
            if (Queue.IsEmpty)
            {
                // Give the current batch time to finish its append.
                await Task.Delay(120).ConfigureAwait(true);
                if (Queue.IsEmpty)
                {
                    return;
                }
            }

            await Task.Delay(50).ConfigureAwait(true);
        }
    }

    private static async Task WriteLoopAsync()
    {
        while (true)
        {
            await Signal.WaitAsync().ConfigureAwait(false);
            // Coalesce a burst into one append.
            await Task.Delay(100).ConfigureAwait(false);

            var builder = new StringBuilder();
            var dropped = Interlocked.Exchange(ref _dropped, 0);
            if (dropped > 0)
            {
                builder.Append('[').Append(DateTime.Now.ToString("HH:mm:ss.fff"))
                    .Append("] (log queue dropped ").Append(dropped).Append(" lines)").Append(Environment.NewLine);
            }

            while (builder.Length < 256 * 1024 && Queue.TryDequeue(out var line))
            {
                builder.Append(line);
            }

            if (builder.Length == 0)
            {
                continue;
            }

            Append(builder.ToString());
        }
    }

    private static void Append(string text)
    {
        var directories = new[]
        {
            _directory,
            Path.Combine(Path.GetTempPath(), "CloudTV", "logs"),
        };
        foreach (var directory in directories)
        {
            try
            {
                Directory.CreateDirectory(directory);
                var path = Path.Combine(directory, $"cloudtv-{DateTime.Now:yyyyMMdd}.log");
                if (File.Exists(path) && new FileInfo(path).Length > MaxFileBytes)
                {
                    path = Path.Combine(directory, $"cloudtv-{DateTime.Now:yyyyMMdd-HHmmss-fff}.log");
                }

                File.AppendAllText(path, text, new UTF8Encoding(false));
                return;
            }
            catch
            {
                // Try the next directory; logging must never take the app down.
            }
        }
    }

    private static string DefaultDirectory()
    {
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        return string.IsNullOrEmpty(local)
            ? Path.Combine(Path.GetTempPath(), "CloudTV", "logs")
            : Path.Combine(local, "CloudTV", "logs");
    }

    private static void Prune(string directory)
    {
        try
        {
            if (!Directory.Exists(directory))
            {
                return;
            }

            var cutoff = DateTime.Now.AddDays(-14);
            foreach (var file in new DirectoryInfo(directory).EnumerateFiles("cloudtv-*.log"))
            {
                if (file.LastWriteTime < cutoff)
                {
                    try { file.Delete(); } catch { }
                }
            }

            foreach (var file in new DirectoryInfo(directory).EnumerateFiles("mpv-*.log"))
            {
                if (file.LastWriteTime < cutoff)
                {
                    try { file.Delete(); } catch { }
                }
            }
        }
        catch
        {
            // Pruning is best-effort.
        }
    }
}
