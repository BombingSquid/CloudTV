using System.Buffers;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Text;

namespace CloudTv.Desktop.Services;

public readonly record struct RangeRequest(long Start, long EndExclusive);

/// <summary>
/// Minimal localhost HTTP range server over a seekable streaming source.
/// Shared by the app and the TorrentProbe CLI test harness.
/// It avoids HttpListener's URL ACL requirement on Windows.
/// </summary>
public sealed class RangeHttpServer : IAsyncDisposable
{
    private readonly Func<RangeRequest, CancellationToken, Task<Stream>> _openStream;
    private readonly bool _sharedSource;
    private readonly long _length;
    private readonly TcpListener _listener;
    private readonly CancellationTokenSource _stop = new();
    private readonly SemaphoreSlim _readLock = new(1, 1);
    private readonly object _requestGate = new();
    private readonly string _token = Guid.NewGuid().ToString("N");
    private readonly string _contentType;
    private readonly Task _acceptLoop;
    private readonly ConcurrentDictionary<Task, byte> _handlers = new();
    private readonly object _disposeGate = new();
    private Task? _disposeTask;
    private CancellationTokenSource? _activeRequest;
    private int _requestCounter;

    public string Url { get; }

    public RangeHttpServer(Stream source, string fileNameWithExtension)
        : this((_, _) => Task.FromResult(source), source.Length, fileNameWithExtension, sharedSource: true)
    {
    }

    /// <summary>
    /// Concurrent mode: every HTTP request gets its own stream from
    /// <paramref name="openStream"/>. Media players probe the container index
    /// (MP4 moov / MKV cues) at the end of the file while still reading the
    /// head, so those requests must not queue behind each other.
    /// </summary>
    public RangeHttpServer(
        Func<CancellationToken, Task<Stream>> openStream,
        long length,
        string fileNameWithExtension)
        : this((_, token) => openStream(token), length, fileNameWithExtension, sharedSource: false)
    {
    }

    /// <summary>
    /// Same as above, but exposes the client's requested range so a streaming
    /// scheduler can classify main playback reads vs small tail/index probes.
    /// </summary>
    public RangeHttpServer(
        Func<RangeRequest, CancellationToken, Task<Stream>> openStream,
        long length,
        string fileNameWithExtension)
        : this(openStream, length, fileNameWithExtension, sharedSource: false)
    {
    }

    private RangeHttpServer(
        Func<RangeRequest, CancellationToken, Task<Stream>> openStream,
        long length,
        string fileNameWithExtension,
        bool sharedSource)
    {
        _openStream = openStream;
        _sharedSource = sharedSource;
        _length = length;
        _contentType = ContentTypeFor(fileNameWithExtension);
        _listener = new TcpListener(IPAddress.Loopback, 0);
        _listener.Start();
        var port = ((IPEndPoint)_listener.LocalEndpoint).Port;
        var extension = Path.GetExtension(fileNameWithExtension);
        Url = $"http://127.0.0.1:{port}/{_token}/stream{extension}";
        _acceptLoop = Task.Run(AcceptLoopAsync);
    }

    private async Task AcceptLoopAsync()
    {
        while (!_stop.IsCancellationRequested)
        {
            TcpClient client;
            try
            {
                client = await _listener.AcceptTcpClientAsync(_stop.Token);
            }
            catch (OperationCanceledException)
            {
                break;
            }
            catch (SocketException)
            {
                if (_stop.IsCancellationRequested) break;
                continue;
            }

            TrackHandler(client);
        }
    }

    private void TrackHandler(TcpClient client)
    {
        var task = Task.Run(() => RunClientAsync(client));
        _handlers[task] = 0;
        _ = task.ContinueWith(
            completed => _handlers.TryRemove(completed, out _),
            CancellationToken.None,
            TaskContinuationOptions.ExecuteSynchronously,
            TaskScheduler.Default);
    }

    private async Task RunClientAsync(TcpClient client)
    {
        try
        {
            await HandleClientAsync(client);
        }
        catch (Exception ex)
        {
            App.Log("RangeHttpServer handler failed: " + ex.GetType().Name + ": " + ex.Message);
        }
    }

    private async Task HandleClientAsync(TcpClient client)
    {
        using (client)
        {
            try
            {
                client.NoDelay = true;
                await using var network = client.GetStream();
                var head = await ReadRequestHeadAsync(network, _stop.Token);
                if (head is null) return;

                var lines = head.Split("\r\n");
                var parts = lines[0].Split(' ');
                if (parts.Length < 3)
                {
                    await WriteStatusAsync(network, 400, "Bad Request");
                    return;
                }

                var method = parts[0].ToUpperInvariant();
                var target = parts[1];
                if (!target.StartsWith("/" + _token + "/", StringComparison.Ordinal))
                {
                    await WriteStatusAsync(network, 404, "Not Found");
                    return;
                }

                if (method is not ("GET" or "HEAD"))
                {
                    await WriteStatusAsync(network, 405, "Method Not Allowed");
                    return;
                }

                var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var line in lines.Skip(1))
                {
                    var colon = line.IndexOf(':');
                    if (colon > 0)
                    {
                        headers[line[..colon].Trim()] = line[(colon + 1)..].Trim();
                    }
                }

                headers.TryGetValue("Range", out var rangeHeader);
                if (!TryResolveRange(rangeHeader, out var start, out var end, out var rangeValid))
                {
                    await WriteAsync(
                        network,
                        $"HTTP/1.1 416 Range Not Satisfiable\r\nAccept-Ranges: bytes\r\nContent-Range: bytes */{_length}\r\nConnection: close\r\n\r\n",
                        _stop.Token);
                    return;
                }

                var partial = rangeHeader is not null;
                var status = partial
                    ? "HTTP/1.1 206 Partial Content"
                    : "HTTP/1.1 200 OK";
                var length = end - start + 1;
                var responseHeaders = new StringBuilder();
                responseHeaders.Append(status).Append("\r\n");
                responseHeaders.Append("Content-Type: ").Append(_contentType).Append("\r\n");
                responseHeaders.Append("Accept-Ranges: bytes\r\n");
                if (partial)
                {
                    responseHeaders.Append("Content-Range: bytes ")
                        .Append(start).Append('-').Append(end).Append('/').Append(_length).Append("\r\n");
                }

                responseHeaders.Append("Content-Length: ").Append(length).Append("\r\n");
                responseHeaders.Append("Cache-Control: no-store\r\n");
                responseHeaders.Append("Connection: close\r\n\r\n");
                await WriteAsync(network, responseHeaders.ToString(), _stop.Token);

                if (method == "HEAD") return;

                Stream? ownStream = null;
                Stream source;
                CancellationTokenSource requestCts;
                if (_sharedSource)
                {
                    // One shared stream: requests take turns, and a new seek releases
                    // the previous read that may be stuck on a slow piece.
                    lock (_requestGate)
                    {
                        _activeRequest?.Cancel();
                        requestCts = CancellationTokenSource.CreateLinkedTokenSource(_stop.Token);
                        _activeRequest = requestCts;
                    }
                }
                else
                {
                    requestCts = CancellationTokenSource.CreateLinkedTokenSource(_stop.Token);
                    // mpv aborts the old range connection when it seeks. The
                    // socket's FIN is otherwise only noticed after a blocked
                    // source.ReadAsync returns, leaving the stale reader (and
                    // its piece deadlines) alive. Watch the socket and cancel
                    // the request token so the read unwinds promptly.
                    _ = MonitorClientDisconnectAsync(client, requestCts);
                }

                var token = requestCts.Token;
                var requestId = Interlocked.Increment(ref _requestCounter);
                var stopwatch = Stopwatch.StartNew();
                var firstByteAt = -1.0;
                long sent = 0;
                App.Log($"RangeReq #{requestId} start bytes={start}-{end} ({length / 1024d / 1024d:0.00} MB)");
                var buffer = ArrayPool<byte>.Shared.Rent(64 * 1024);
                try
                {
                    var holdsLock = false;
                    if (_sharedSource)
                    {
                        await _readLock.WaitAsync(token);
                        holdsLock = true;
                        if (stopwatch.ElapsedMilliseconds > 300)
                        {
                            App.Log($"RangeReq #{requestId} acquired read lock after {stopwatch.Elapsed.TotalSeconds:0.00}s");
                        }
                    }

                    source = await _openStream(new RangeRequest(start, end + 1), token);
                    if (!_sharedSource)
                    {
                        ownStream = source;
                    }

                    try
                    {
                        source.Seek(start, SeekOrigin.Begin);
                        var remaining = length;
                        while (remaining > 0 && IsClientConnected(client))
                        {
                            var want = (int)Math.Min(buffer.Length, remaining);
                            var readStarted = stopwatch.Elapsed;
                            var read = await source.ReadAsync(buffer.AsMemory(0, want), token);
                            if (read == 0) break;
                            if (firstByteAt < 0)
                            {
                                firstByteAt = stopwatch.Elapsed.TotalSeconds;
                                App.Log($"RangeReq #{requestId} first byte after {firstByteAt:0.00}s (read={read / 1024d:0} KB took {(stopwatch.Elapsed - readStarted).TotalSeconds:0.00}s)");
                            }

                            await network.WriteAsync(buffer.AsMemory(0, read), token);
                            remaining -= read;
                            sent += read;
                        }

                        await network.FlushAsync(token);
                        App.Log($"RangeReq #{requestId} done bytes={sent / 1024d / 1024d:0.00} MB ttfb={firstByteAt:0.00}s total={stopwatch.Elapsed.TotalSeconds:0.00}s");
                    }
                    finally
                    {
                        if (holdsLock)
                        {
                            _readLock.Release();
                        }
                    }
                }
                catch (OperationCanceledException)
                {
                    App.Log($"RangeReq #{requestId} cancelled after {stopwatch.Elapsed.TotalSeconds:0.00}s sent={sent / 1024d / 1024d:0.00} MB ttfb={firstByteAt:0.00}s");
                    throw;
                }
                finally
                {
                    ArrayPool<byte>.Shared.Return(buffer);
                    if (ownStream is not null)
                    {
                        try { await ownStream.DisposeAsync(); } catch { }
                    }

                    if (!_sharedSource)
                    {
                        requestCts.Dispose();
                    }
                }
            }
            catch (OperationCanceledException) { }
            catch (Exception ex) when (ex is IOException or SocketException or ObjectDisposedException)
            {
                App.Log("RangeHttpServer read failed: " + ex.Message);
            }
        }
    }

    /// <summary>True while the player still has its socket open for this request.</summary>
    private static bool IsClientConnected(TcpClient client)
    {
        try
        {
            var socket = client.Client;
            return !socket.Poll(0, SelectMode.SelectRead) || socket.Available > 0;
        }
        catch (Exception ex) when (ex is SocketException or ObjectDisposedException)
        {
            return false;
        }
    }

    private static async Task MonitorClientDisconnectAsync(TcpClient client, CancellationTokenSource requestCts)
    {
        try
        {
            while (true)
            {
                await Task.Delay(200, requestCts.Token);
                var socket = client.Client;
                if (socket.Poll(0, SelectMode.SelectRead) && socket.Available == 0)
                {
                    requestCts.Cancel();
                    return;
                }
            }
        }
        catch (Exception ex) when (ex is OperationCanceledException or ObjectDisposedException or SocketException)
        {
            // Normal completion or server disposal.
        }
    }

    private bool TryResolveRange(string? header, out long start, out long end, out bool valid)
    {
        start = 0;
        end = _length - 1;
        valid = true;
        if (string.IsNullOrWhiteSpace(header)) return true;
        if (!header.StartsWith("bytes=", StringComparison.OrdinalIgnoreCase))
        {
            valid = false;
            return false;
        }

        var spec = header["bytes=".Length..].Split(',')[0].Trim();
        var dash = spec.IndexOf('-');
        if (dash < 0)
        {
            valid = false;
            return false;
        }

        var left = spec[..dash].Trim();
        var right = spec[(dash + 1)..].Trim();

        if (left.Length == 0)
        {
            if (!long.TryParse(right, out var suffix) || suffix <= 0)
            {
                valid = false;
                return false;
            }

            start = Math.Max(0, _length - suffix);
            end = _length - 1;
        }
        else
        {
            if (!long.TryParse(left, out start) || start < 0 || start >= _length)
            {
                valid = false;
                return false;
            }

            if (right.Length > 0)
            {
                if (!long.TryParse(right, out end) || end < start)
                {
                    valid = false;
                    return false;
                }

                end = Math.Min(end, _length - 1);
            }
        }

        return true;
    }

    private static async Task<string?> ReadRequestHeadAsync(NetworkStream network, CancellationToken token)
    {
        var accumulated = new MemoryStream();
        var buffer = new byte[4096];
        while (accumulated.Length < 64 * 1024)
        {
            var read = await network.ReadAsync(buffer, token);
            if (read == 0) return null;
            accumulated.Write(buffer, 0, read);
            var bytes = accumulated.GetBuffer().AsSpan(0, (int)accumulated.Length);
            var marker = bytes.IndexOf("\r\n\r\n"u8);
            if (marker >= 0)
            {
                return Encoding.ASCII.GetString(bytes[..marker]);
            }
        }

        return null;
    }

    private static async Task WriteAsync(NetworkStream network, string text, CancellationToken token)
    {
        var bytes = Encoding.ASCII.GetBytes(text);
        await network.WriteAsync(bytes, token);
    }

    private static async Task WriteStatusAsync(NetworkStream network, int code, string reason)
    {
        await WriteAsync(
            network,
            $"HTTP/1.1 {code} {reason}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            CancellationToken.None);
    }

    private static string ContentTypeFor(string fileName) =>
        Path.GetExtension(fileName).ToLowerInvariant() switch
        {
            ".mp4" or ".m4v" => "video/mp4",
            ".webm" => "video/webm",
            ".mkv" => "video/x-matroska",
            ".avi" => "video/x-msvideo",
            ".mov" => "video/quicktime",
            ".ts" or ".m2ts" => "video/mp2t",
            _ => "application/octet-stream",
        };

    public async ValueTask DisposeAsync()
    {
        Task disposeTask;
        lock (_disposeGate)
        {
            _disposeTask ??= DisposeCoreAsync();
            disposeTask = _disposeTask;
        }

        await disposeTask;
    }

    private async Task DisposeCoreAsync()
    {
        _stop.Cancel();
        _listener.Stop();
        try { await _acceptLoop; } catch { }

        // AcceptLoop is done, so no new handler can be added. Wait for every
        // request handler to unwind before the caller detaches libtorrent or
        // releases an HTTP stream.
        var handlers = _handlers.Keys.ToArray();
        var drained = true;
        if (handlers.Length > 0)
        {
            try
            {
                await Task.WhenAll(handlers).WaitAsync(TimeSpan.FromSeconds(5));
            }
            catch (TimeoutException)
            {
                drained = false;
                App.Log($"RangeHttpServer: {_handlers.Count} request handler(s) did not stop within 5s");
            }
            catch (Exception ex)
            {
                App.Log("RangeHttpServer: request handler drain failed: " + ex.Message);
            }
        }

        if (drained)
        {
            _stop.Dispose();
        }
    }
}
