using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using MonoTorrent;
using MonoTorrent.Client;
using TorrentProbe;

// Small CLI used to validate real torrent streaming independently of the UI.
// Usage: dotnet run --project windows/tools/TorrentProbe -- "<magnet uri>" [cache dir] [timeout seconds]

if (args.Length < 1)
{
    Console.Error.WriteLine("usage: TorrentProbe <magnet uri> [cache dir] [timeout seconds]");
    return 2;
}

var magnetText = args[0];
var cacheDir = args.Length > 1 ? args[1] : Path.Combine(Path.GetTempPath(), "cloudtv-torrent-probe");
var timeoutSeconds = args.Length > 2 ? int.Parse(args[2]) : 90;
Directory.CreateDirectory(cacheDir);

if (!MagnetLink.TryParse(magnetText, out var magnet))
{
    Console.Error.WriteLine("Invalid magnet URI.");
    return 2;
}

var port = GetFreePort();
var settings = new EngineSettingsBuilder
{
    AllowPortForwarding = false,
    AutoSaveLoadDhtCache = false,
    AutoSaveLoadFastResume = false,
    AutoSaveLoadMagnetLinkMetadata = false,
    CacheDirectory = Path.Combine(cacheDir, ".engine"),
    HttpStreamingPrefix = $"http://127.0.0.1:{port}/",
}.ToSettings();

using var engine = new ClientEngine(settings);
Console.WriteLine($"engine port={port} cache={cacheDir} hash={magnet.InfoHashes.V1OrV2}");
var manager = await engine.AddStreamingAsync(magnet, cacheDir);
manager.TorrentStateChanged += (_, e) => Console.WriteLine($"[state] {e.OldState} -> {e.NewState}");
manager.PeerConnected += (_, e) => Console.WriteLine($"[peer] {e.Peer.Uri}");
await manager.StartAsync();

using var metadataCts = new CancellationTokenSource(TimeSpan.FromSeconds(timeoutSeconds));
Console.WriteLine("waiting for metadata...");
try
{
    await manager.WaitForMetadataAsync(metadataCts.Token);
}
catch (OperationCanceledException)
{
    Console.WriteLine($"metadata timeout. state={manager.State}, connections={manager.OpenConnections}");
    return 1;
}

Console.WriteLine($"metadata OK. name={manager.Torrent?.Name}");
foreach (var listedFile in manager.Files)
{
    Console.WriteLine($"{listedFile.Length,15} {listedFile.Path}");
}

var videoExtensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
{
    ".mkv", ".mp4", ".avi", ".mov", ".m4v", ".webm", ".ts", ".m2ts",
};

var file = manager.Files
    .Where(candidate => videoExtensions.Contains(Path.GetExtension(candidate.Path)))
    .OrderByDescending(candidate => candidate.Length)
    .FirstOrDefault();

if (file is null)
{
    Console.WriteLine("No video file found.");
    return 1;
}

Console.WriteLine($"selected: {file.Path} ({file.Length} bytes)");
foreach (var f in manager.Files)
{
    await manager.SetFilePriorityAsync(f, f == file ? Priority.High : Priority.DoNotDownload);
}

using var streamCts = new CancellationTokenSource(TimeSpan.FromSeconds(timeoutSeconds));
Console.WriteLine("creating HTTP stream...");
var streamSource = await manager.StreamProvider.CreateStreamAsync(file, prebuffer: false, streamCts.Token);
await using var server = new RangeHttpServer(streamSource, file.Path);
Console.WriteLine($"stream URL: {server.Url}");

using var client = new HttpClient { Timeout = Timeout.InfiniteTimeSpan };
using var request = new HttpRequestMessage(HttpMethod.Get, server.Url);
request.Headers.Range = new System.Net.Http.Headers.RangeHeaderValue(0, 1024 * 1024 - 1);
var sw = Stopwatch.StartNew();
using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, streamCts.Token);
Console.WriteLine($"http {(int)response.StatusCode}, content-range={response.Content.Headers.ContentRange}, length={response.Content.Headers.ContentLength}");
await using var stream = await response.Content.ReadAsStreamAsync(streamCts.Token);
var buffer = new byte[64 * 1024];
long total = 0;
while (total < 1024 * 1024)
{
    var read = await stream.ReadAsync(buffer, streamCts.Token);
    if (read == 0)
    {
        break;
    }

    total += read;
}

sw.Stop();
Console.WriteLine($"received {total} bytes in {sw.Elapsed.TotalSeconds:0.0}s => {(total / 1024.0 / Math.Max(sw.Elapsed.TotalSeconds, 0.001)):0} KB/s");
Console.WriteLine($"progress={manager.Progress:0.00}% download={manager.Monitor.DownloadRate / 1024.0:0} KB/s connections={manager.OpenConnections}");
Console.WriteLine(total >= 1024 * 1024 ? "PROBE_OK" : "PROBE_SHORT_READ");
streamSource.Dispose();
await manager.StopAsync();
return total >= 1024 * 1024 ? 0 : 1;

static int GetFreePort()
{
    var listener = new TcpListener(IPAddress.Loopback, 0);
    listener.Start();
    var port = ((IPEndPoint)listener.LocalEndpoint).Port;
    listener.Stop();
    return port;
}
