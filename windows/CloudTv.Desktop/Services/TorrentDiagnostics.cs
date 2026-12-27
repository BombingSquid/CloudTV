using System.Net.Http.Headers;
using System.Text;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>Developer-only CLI harness: CloudTv.exe --torrent-test &lt;magnet&gt; &lt;log-file&gt;</summary>
internal static class TorrentDiagnostics
{
    public static async Task RunAsync(string magnet, string logPath)
    {
        var log = new StringBuilder();
        void Write(string line)
        {
            log.AppendLine($"[{DateTime.Now:HH:mm:ss.fff}] {line}");
            try { File.WriteAllText(logPath, log.ToString()); } catch { }
        }

        try
        {
            Write("torrent test start");
            var hashStart = magnet.IndexOf("btih:", StringComparison.OrdinalIgnoreCase);
            var hash = hashStart >= 0 && magnet.Length >= hashStart + 45
                ? magnet.Substring(hashStart + 5, 40).ToLowerInvariant()
                : string.Empty;
            var item = new MediaItem { Id = "torrent-test", Title = "Sintel", OriginalTitle = "Sintel", Year = 2010 };
            var source = new SourceCandidate
            {
                Id = hash,
                ProviderId = "magnet",
                ProviderName = "免费磁力",
                ProviderGlyph = "磁",
                ProviderColor = "#D9772E",
                FileName = "Sintel.2010.1080p.mkv",
                Tags = ["1080P"],
                SizeText = "557 MB",
                Audio = "—",
                Subtitle = "—",
                Score = 1,
                Seeders = 100,
                InfoHash = hash,
                MagnetUri = magnet,
            };
            var progress = new Progress<TorrentStatus>(status =>
                Write($"stage={status.Stage} msg={status.Message} conn={status.Connections} percent={status.Percent:0.0} rate={status.BytesPerSecond:0}"));
            using var cts = new CancellationTokenSource(TimeSpan.FromSeconds(50));
            var session = await TorrentStreamService.Shared.StartAsync(item, source, 0, 0, App.StorageRoot, progress, cts.Token);
            Write($"SESSION URL={session.Url} file={session.FileName} length={session.FileLength}");
            Write("torrent_probe=OK (metadata + HTTP stream ready)");
            await session.DisposeAsync();
            Environment.Exit(0);
        }
        catch (Exception ex)
        {
            Write("ERROR " + ex);
            Environment.Exit(1);
        }
    }
}
