using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using CloudTv.Desktop;
using CloudTv.Desktop.Models;
using CloudTv.Desktop.Services;

namespace ArchitectureTests;

internal static class Program
{
    private static readonly byte[] Content = CreateContent(256 * 1024);
    private static int _passed;
    private static int _failed;

    public static async Task<int> Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "--job-child")
        {
            return RunJobChild();
        }

        await Test("Range: sequential read and seek return the exact bytes", RangeReadAndSeek);
        await Test("Range: HTTP 200 is rejected at a non-zero offset", RangeRejects200AfterSeek);
        await Test("Range: credentials stay on the provider HTTPS site only", CredentialsAreSiteScoped);
        await Test("Range: transient 503 is retried", Transient503IsRetried);
        await Test("Range: cancellation interrupts a stalled response", StalledRequestCanBeCancelled);
        await Test("Range: one upstream request covers a 4 MiB read-ahead window", ReadAheadCoalescesRequests);
        await Test("RangeHttpServer: dispose drains request handlers", RangeServerDisposeDrainsHandlers);
        await Test("RangeHttpServer: client disconnect cancels a blocked source read", ClientDisconnectCancelsBlockedRead);
        await Test("RangeHttpServer: dispose is idempotent", RangeServerDisposeIsIdempotent);
        await Test("Job object: Environment.Exit kills the child process", JobObjectKillsOnParentExit);
        await Test("Single instance: second guard in the same process is refused", SingleInstanceIsExclusive);
        await Test("State: history is kept per episode and survives a reload", StateHistoryIsPerEpisodeAndPersists);
        await Test("State: a corrupt state.json falls back to the valid backup", StateRecoversFromBackup);
        await Test("Credentials: legacy plaintext sessions migrate to DPAPI", CredentialsMigrateToDpapi);
        await Test("Credentials: save / read / clear round-trip through DPAPI", CredentialsRoundTrip);

        Console.WriteLine($"{_passed} passed, {_failed} failed");
        return _failed == 0 ? 0 : 1;
    }

    private static async Task Test(string name, Func<Task> body)
    {
        try
        {
            await body();
            _passed++;
            Console.WriteLine($"PASS  {name}");
        }
        catch (Exception ex)
        {
            _failed++;
            Console.WriteLine($"FAIL  {name}");
            Console.WriteLine("      " + ex);
        }
    }

    private static async Task RangeReadAndSeek()
    {
        await using var server = new TestHttpServer((request, _) => Task.FromResult(RangeResponse(request)));
        await using var stream = new HttpRangeStream(server.Url("/file"), Content.Length, "secret-cookie", "https://pan.example/", "test-ua");

        var first = new byte[70_000];
        var read = await FillAsync(stream, first);
        Equal(first.Length, read, "first read size");
        SequenceEqual(Content.AsSpan(0, read), first, "prefix");

        stream.Seek(123_457, SeekOrigin.Begin);
        var middle = new byte[90_000];
        read = await FillAsync(stream, middle);
        Equal(middle.Length, read, "middle read size");
        SequenceEqual(Content.AsSpan(123_457, read), middle, "middle");

        stream.Seek(-10_000, SeekOrigin.End);
        var tail = new byte[20_000];
        read = await FillAsync(stream, tail);
        Equal(10_000, read, "tail read size");
        SequenceEqual(Content.AsSpan(Content.Length - 10_000), tail.AsSpan(0, read), "tail");
    }

    private static async Task RangeRejects200AfterSeek()
    {
        await using var server = new TestHttpServer((_, _) => Task.FromResult(new TestResponse(
            200, "OK", new Dictionary<string, string> { ["Content-Type"] = "application/octet-stream" }, Content)));
        await using var stream = new HttpRangeStream(server.Url("/ignore-range"), Content.Length, "", "", "test-ua");

        var first = new byte[1000];
        Equal(first.Length, await FillAsync(stream, first), "initial 200 read");
        SequenceEqual(Content.AsSpan(0, first.Length), first, "initial bytes");

        stream.Seek(5000, SeekOrigin.Begin);
        var buffer = new byte[1000];
        var threw = false;
        try
        {
            await stream.ReadAsync(buffer);
        }
        catch (IOException ex)
        {
            threw = ex.Message.Contains("200", StringComparison.Ordinal);
        }

        True(threw, "a 200 response at offset 5000 must throw");
        Equal(5000L, stream.Position, "position must not advance after the rejected response");
    }

    private static Task CredentialsAreSiteScoped()
    {
        using var stream = new HttpRangeStream(
            "https://drive-pc.quark.cn/file", 10, "cookie", "https://pan.quark.cn/", "ua");
        True(stream.IsProviderSite(new Uri("https://drive.quark.cn/file")), "same registrable site");
        True(stream.IsProviderSite(new Uri("https://drive-pc.quark.cn:8443/file")), "same host, another port");
        True(!stream.IsProviderSite(new Uri("https://evil.example/file")), "other host");
        True(!stream.IsProviderSite(new Uri("https://quark.cn.evil.example/file")), "lookalike suffix");
        True(!stream.IsProviderSite(new Uri("http://drive-pc.quark.cn/file")), "downgraded scheme");
        return Task.CompletedTask;
    }

    private static async Task Transient503IsRetried()
    {
        var requests = 0;
        await using var server = new TestHttpServer((request, _) =>
        {
            if (Interlocked.Increment(ref requests) <= 2)
            {
                return Task.FromResult(new TestResponse(503, "Service Unavailable", new Dictionary<string, string>(), []));
            }

            return Task.FromResult(RangeResponse(request));
        });
        await using var stream = new HttpRangeStream(server.Url("/file"), Content.Length, "", "", "test-ua");
        var buffer = new byte[4096];
        var read = await FillAsync(stream, buffer);
        Equal(buffer.Length, read, "read after retries");
        SequenceEqual(Content.AsSpan(0, read), buffer, "retried bytes");
        True(requests >= 3, "the first two attempts should have failed with 503");
    }

    private static async Task StalledRequestCanBeCancelled()
    {
        await using var server = new TestHttpServer(async (_, token) =>
        {
            await Task.Delay(TimeSpan.FromSeconds(30), token);
            return new TestResponse(200, "OK", new Dictionary<string, string>(), Content);
        });
        await using var stream = new HttpRangeStream(server.Url("/stall"), Content.Length, "", "", "test-ua");
        using var cts = new CancellationTokenSource(TimeSpan.FromMilliseconds(400));
        var stopwatch = Stopwatch.StartNew();
        var threw = false;
        try
        {
            await stream.ReadAsync(new byte[1024], cts.Token);
        }
        catch (OperationCanceledException)
        {
            threw = true;
        }

        True(threw, "the stalled read should be cancelled");
        True(stopwatch.Elapsed < TimeSpan.FromSeconds(3), "cancellation should not wait for the response");
    }

    private static async Task ReadAheadCoalescesRequests()
    {
        var large = CreateContent(5 * 1024 * 1024);
        var requests = 0;
        await using var server = new TestHttpServer((request, _) =>
        {
            Interlocked.Increment(ref requests);
            return Task.FromResult(RangeResponse(request, large));
        });
        await using var stream = new HttpRangeStream(server.Url("/large"), large.Length, "", "", "test-ua");
        var buffer = new byte[64 * 1024];
        long total = 0;
        while (total < large.Length)
        {
            var read = await stream.ReadAsync(buffer);
            if (read == 0)
            {
                break;
            }

            SequenceEqual(large.AsSpan((int)total, read), buffer.AsSpan(0, read), $"chunk at {total}");
            total += read;
        }

        Equal((long)large.Length, total, "large file length");
        Equal(2, requests, "5 MiB should take two 4 MiB range requests, not one request per 64 KiB read");
    }

    private static async Task RangeServerDisposeDrainsHandlers()
    {
        var readStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var readStopped = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var stream = new BlockingSeekableStream(1_000_000, readStarted, readStopped);
        var server = new RangeHttpServer(_ => Task.FromResult<Stream>(stream), 1_000_000, "blocked.mkv");
        using var client = new HttpClient();
        using var request = new HttpRequestMessage(HttpMethod.Get, server.Url);
        request.Headers.TryAddWithoutValidation("Range", "bytes=0-999999");
        using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead);
        Equal(206, (int)response.StatusCode, "local range server status");
        await using var body = await response.Content.ReadAsStreamAsync();
        var clientRead = body.ReadAsync(new byte[1024]).AsTask();
        await readStarted.Task.WaitAsync(TimeSpan.FromSeconds(5));

        var stopwatch = Stopwatch.StartNew();
        await server.DisposeAsync();
        stopwatch.Stop();
        True(stopwatch.Elapsed < TimeSpan.FromSeconds(4), "dispose should not block for 5s while the read honours cancellation");
        True(readStopped.Task.IsCompleted, "the request handler must have stopped before dispose returned");
        try { await clientRead.WaitAsync(TimeSpan.FromSeconds(2)); } catch { }
    }

    private static async Task RangeServerDisposeIsIdempotent()
    {
        var stream = new MemoryStream(Content);
        var server = new RangeHttpServer(stream, "file.bin");
        using var client = new HttpClient();
        var bytes = await client.GetByteArrayAsync(server.Url);
        SequenceEqual(Content, bytes, "full download from the local range server");
        await server.DisposeAsync();
        await server.DisposeAsync();
    }

    private static async Task ClientDisconnectCancelsBlockedRead()
    {
        var readStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var readStopped = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var stream = new BlockingSeekableStream(1_000_000, readStarted, readStopped);
        var server = new RangeHttpServer(_ => Task.FromResult<Stream>(stream), 1_000_000, "blocked.mkv");
        using (var client = new HttpClient())
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, server.Url);
            request.Headers.TryAddWithoutValidation("Range", "bytes=0-999999");
            var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead);
            Equal(206, (int)response.StatusCode, "local range server status");
            await readStarted.Task.WaitAsync(TimeSpan.FromSeconds(5));
            response.Dispose();
        }

        await readStopped.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await server.DisposeAsync();
    }

    private static async Task JobObjectKillsOnParentExit()
    {
        var processPath = Environment.ProcessPath
                          ?? throw new InvalidOperationException("cannot resolve the current test host");
        var helperInfo = new ProcessStartInfo
        {
            FileName = processPath,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        if (string.Equals(Path.GetFileNameWithoutExtension(processPath), "dotnet", StringComparison.OrdinalIgnoreCase))
        {
            // "dotnet ArchitectureTests.dll --job-child" instead of apphost exe --job-child.
            helperInfo.ArgumentList.Add(System.Reflection.Assembly.GetEntryAssembly()!.Location);
        }

        helperInfo.ArgumentList.Add("--job-child");
        using var helper = Process.Start(helperInfo) ?? throw new InvalidOperationException("cannot start the job helper");
        var line = await helper.StandardOutput.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(10));
        if (line is null || !line.StartsWith("CHILD_PID=", StringComparison.Ordinal))
        {
            throw new InvalidOperationException("job helper did not report a child pid: " + line + " / " + await helper.StandardError.ReadToEndAsync());
        }

        var childPid = int.Parse(line["CHILD_PID=".Length..]);
        await helper.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(10));
        var deadline = DateTime.UtcNow + TimeSpan.FromSeconds(5);
        while (DateTime.UtcNow < deadline && ProcessStillExists(childPid))
        {
            await Task.Delay(100);
        }

        if (ProcessStillExists(childPid))
        {
            try { Process.GetProcessById(childPid).Kill(entireProcessTree: true); } catch { }
            throw new InvalidOperationException($"child {childPid} survived its parent process (job handle did not kill it)");
        }
    }

    private static int RunJobChild()
    {
        using var child = Process.Start(new ProcessStartInfo
        {
            FileName = "cmd.exe",
            ArgumentList = { "/c", "ping -n 30 127.0.0.1 >nul" },
            UseShellExecute = false,
            CreateNoWindow = true,
        }) ?? throw new InvalidOperationException("cannot start the job test child");
        ChildProcessJob.Attach(child);
        Console.WriteLine("CHILD_PID=" + child.Id);
        Console.Out.Flush();
        Environment.Exit(0);
        return 0;
    }

    private static bool ProcessStillExists(int pid)
    {
        try
        {
            using var process = Process.GetProcessById(pid);
            return !process.HasExited;
        }
        catch (ArgumentException)
        {
            return false;
        }
    }

    private static Task SingleInstanceIsExclusive()
    {
        var scope = "architecture-tests-" + Guid.NewGuid().ToString("N");
        using var first = SingleInstanceGuard.TryAcquire(scope);
        True(first is not null, "first acquire");
        var second = SingleInstanceGuard.TryAcquire(scope);
        True(second is null, "second acquire in the same process");
        second?.Dispose();
        first!.Dispose();
        using var third = SingleInstanceGuard.TryAcquire(scope);
        True(third is not null, "acquire after release");
        return Task.CompletedTask;
    }

    private static async Task StateHistoryIsPerEpisodeAndPersists()
    {
        var directory = CreateTempDirectory("state-history");
        try
        {
            var store = new LocalStore(directory);
            store.ToggleFavorite("interstellar");
            store.RecordPlayback(History("severance", 1, 1, 11));
            store.RecordPlayback(History("severance", 1, 2, 22));
            await store.FlushAsync();

            Equal(2, store.State.History.Count, "two episodes in the same series must both be kept");
            var reloaded = new LocalStore(directory);
            True(reloaded.IsFavorite("interstellar"), "favorite persisted");
            Equal(2, reloaded.State.History.Count, "both episodes persisted");
            Equal(11d, reloaded.State.History.Single(record => record.Episode == 1).PositionSeconds, "episode 1 position");
            Equal(22d, reloaded.State.History.Single(record => record.Episode == 2).PositionSeconds, "episode 2 position");
        }
        finally
        {
            TryDelete(directory);
        }
    }

    private static async Task StateRecoversFromBackup()
    {
        var directory = CreateTempDirectory("state-backup");
        try
        {
            var store = new LocalStore(directory);
            store.ToggleFavorite("interstellar");
            await store.FlushAsync();
            var primary = Path.Combine(directory, "state.json");
            var backup = primary + ".bak";
            File.Copy(primary, backup, overwrite: true);
            await File.WriteAllTextAsync(primary, "{ not valid json");

            var recovered = new LocalStore(directory);
            True(recovered.IsFavorite("interstellar"), "favorite restored from state.json.bak");
            await recovered.FlushAsync();
            True(File.ReadAllText(primary).Contains("interstellar", StringComparison.Ordinal), "primary rewritten from backup");
            True(Directory.GetFiles(directory, "state.json.corrupt-*").Length == 1, "corrupt primary preserved");
            True(new LocalStore(directory).IsFavorite("interstellar"), "subsequent reload is healthy");
        }
        finally
        {
            TryDelete(directory);
        }
    }

    private static Task CredentialsMigrateToDpapi()
    {
        var directory = CreateTempDirectory("credentials-migrate");
        try
        {
            App.StorageRoot = directory;
            var file = Path.Combine(directory, "cloud-session.json");
            File.WriteAllText(file,
                "{\"quark\":{\"Cookie\":\"quark-secret-cookie\",\"SavedAt\":\"2026-01-01T00:00:00+08:00\"}}");
            var session = CloudCredentialStore.Get("quark");
            True(session?.Cookie == "quark-secret-cookie", "legacy cookie readable after migration");
            var stored = File.ReadAllText(file);
            True(!stored.Contains("quark-secret-cookie", StringComparison.Ordinal), "plaintext cookie removed from disk");
            True(stored.Contains("protectedCookie", StringComparison.Ordinal), "new file has protectedCookie");
            True(CloudCredentialStore.Get("quark")?.Cookie == "quark-secret-cookie", "migrated cookie decrypts");
            True(CloudCredentialStore.Get("baidu") is null, "other provider is absent");
        }
        finally
        {
            App.StorageRoot = string.Empty;
            TryDelete(directory);
        }

        return Task.CompletedTask;
    }

    private static Task CredentialsRoundTrip()
    {
        var directory = CreateTempDirectory("credentials-roundtrip");
        try
        {
            App.StorageRoot = directory;
            CloudCredentialStore.Save("baidu", "BDUSS=super-secret; STOKEN=also-secret");
            True(CloudCredentialStore.Get("baidu")?.Cookie == "BDUSS=super-secret; STOKEN=also-secret", "saved cookie");
            True(!File.ReadAllText(Path.Combine(directory, "cloud-session.json")).Contains("super-secret", StringComparison.Ordinal),
                "cookie is not stored in plaintext");
            CloudCredentialStore.Clear("baidu");
            True(CloudCredentialStore.Get("baidu") is null, "cleared cookie is gone");
        }
        finally
        {
            App.StorageRoot = string.Empty;
            TryDelete(directory);
        }

        return Task.CompletedTask;
    }

    private static HistoryRecord History(string mediaId, int season, int episode, double position) => new()
    {
        MediaId = mediaId,
        Season = season,
        Episode = episode,
        PositionSeconds = position,
        WatchedAt = DateTimeOffset.Now,
    };

    private static string CreateTempDirectory(string label)
    {
        var root = Path.Combine(AppContext.BaseDirectory, "test-tmp");
        var path = Path.Combine(root, label + "-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(path);
        return path;
    }

    private static void TryDelete(string directory)
    {
        try { Directory.Delete(directory, recursive: true); } catch { }
    }

    private static TestResponse RangeResponse(TestRequest request, byte[]? content = null)
    {
        content ??= Content;
        if (!request.Headers.TryGetValue("Range", out var rangeHeader) ||
            !TryParseRange(rangeHeader, content.Length, out var start, out var end))
        {
            return new TestResponse(400, "Bad Request", new Dictionary<string, string>(), []);
        }

        var body = content.AsSpan((int)start, (int)(end - start + 1)).ToArray();
        return new TestResponse(206, "Partial Content", new Dictionary<string, string>
        {
            ["Content-Type"] = "application/octet-stream",
            ["Accept-Ranges"] = "bytes",
            ["Content-Range"] = $"bytes {start}-{end}/{content.Length}",
        }, body);
    }

    private static bool TryParseRange(string header, long length, out long start, out long end)
    {
        start = end = 0;
        var match = Regex.Match(header, @"^bytes=(\d+)-(\d*)$");
        if (!match.Success || !long.TryParse(match.Groups[1].Value, out start))
        {
            return false;
        }

        end = match.Groups[2].Value.Length > 0 && long.TryParse(match.Groups[2].Value, out var parsed)
            ? Math.Min(parsed, length - 1)
            : length - 1;
        return start >= 0 && start <= end && end < length;
    }

    private static async Task<int> FillAsync(Stream stream, Memory<byte> buffer)
    {
        var total = 0;
        while (total < buffer.Length)
        {
            var read = await stream.ReadAsync(buffer[total..]);
            if (read == 0)
            {
                break;
            }

            total += read;
        }

        return total;
    }

    private static byte[] CreateContent(int length)
    {
        var bytes = new byte[length];
        for (var i = 0; i < bytes.Length; i++)
        {
            bytes[i] = (byte)((i * 31 + 7) & 0xff);
        }

        return bytes;
    }

    private static void True(bool condition, string message)
    {
        if (!condition)
        {
            throw new InvalidOperationException(message);
        }
    }

    private static void Equal<T>(T expected, T actual, string message)
    {
        if (!EqualityComparer<T>.Default.Equals(expected, actual))
        {
            throw new InvalidOperationException($"{message}: expected {expected}, got {actual}");
        }
    }

    private static void SequenceEqual(ReadOnlySpan<byte> expected, ReadOnlySpan<byte> actual, string message)
    {
        if (!expected.SequenceEqual(actual))
        {
            throw new InvalidOperationException($"{message}: byte sequences differ (expected {expected.Length}, got {actual.Length})");
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsProcessInJob(IntPtr processHandle, IntPtr job, out bool result);
}

internal sealed class BlockingSeekableStream : Stream
{
    private readonly long _length;
    private readonly TaskCompletionSource _started;
    private readonly TaskCompletionSource _stopped;
    private long _position;

    public BlockingSeekableStream(long length, TaskCompletionSource started, TaskCompletionSource stopped)
    {
        _length = length;
        _started = started;
        _stopped = stopped;
    }

    public override bool CanRead => true;
    public override bool CanSeek => true;
    public override bool CanWrite => false;
    public override long Length => _length;

    public override long Position
    {
        get => _position;
        set => _position = value;
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        _started.TrySetResult();
        try
        {
            await Task.Delay(Timeout.InfiniteTimeSpan, cancellationToken);
            return 0;
        }
        catch (OperationCanceledException)
        {
            _stopped.TrySetResult();
            throw;
        }
    }

    public override int Read(byte[] buffer, int offset, int count) =>
        ReadAsync(buffer.AsMemory(offset, count)).AsTask().GetAwaiter().GetResult();
    public override long Seek(long offset, SeekOrigin origin) => _position = offset;
    public override void Flush() { }
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
}
