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

        await Test("Subtitles: local Chinese SRT, ASS, SSA, VTT, corrupt, missing and unsupported files", LocalSubtitleCues);
        await Test("Quark: validate share links, passcodes and search results", ParseShares);
        await Test("Quark: read file length and accept only expected HTTPS media hosts", ReadQuarkMedia);
        await Test("Quark: select the exact season and episode", SelectEpisode);
        await Test("Range: invalid response ranges are rejected", RejectsMalformedRanges);
        await Test("Range: concurrent expired links re-resolve once and preserve offsets", RefreshExpiredLink);
        await Test("Range: sequential read and seek return the exact bytes", RangeReadAndSeek);
        await Test("Range: HTTP 200 is rejected at a non-zero offset", RangeRejects200AfterSeek);
        await Test("Range: credentials stay on the provider HTTPS site only", CredentialsAreSiteScoped);
        await Test("Range: transient 503 is retried", Transient503IsRetried);
        await Test("Range: cancellation interrupts a stalled response", StalledRequestCanBeCancelled);
        await Test("Range: one upstream request covers a 4 MiB read-ahead window", ReadAheadCoalescesRequests);
        await Test("RangeHttpServer: the loopback proxy serves exact seek bytes over a redirected upstream", LoopbackSeek);
        await Test("RangeHttpServer: dispose drains request handlers", RangeServerDisposeDrainsHandlers);
        await Test("RangeHttpServer: client disconnect cancels a blocked source read", ClientDisconnectCancelsBlockedRead);
        await Test("RangeHttpServer: dispose is idempotent", RangeServerDisposeIsIdempotent);
        await Test("Single instance: second guard in the same process is refused", SingleInstanceIsExclusive);
        await Test("State: history is kept per episode and survives a reload", StateHistoryIsPerEpisodeAndPersists);
        await Test("State: a corrupt state.json falls back to the valid backup", StateRecoversFromBackup);
        if (OperatingSystem.IsWindows())
        {
            await Test("Job object: Environment.Exit kills the child process", JobObjectKillsOnParentExit);
            await Test("Credentials: save, read, corrupt and clear a DPAPI session", CredentialsRoundTrip);
        }
        else
        {
            Console.WriteLine("SKIP  Windows Job Object and DPAPI tests require Windows");
        }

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
        await using var stream = new HttpRangeStream(server.Url("/file"), Content.Length, "", "", "test-ua");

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
        True(QuarkHosts.IsAccount(new Uri("https://drive.quark.cn/file")), "same provider");
        True(!QuarkHosts.IsAccount(new Uri("https://drive-pc.quark.cn:8443/file")), "non-default port");
        True(!QuarkHosts.IsAccount(new Uri("https://quark.cn.other.example/file")), "lookalike suffix");
        True(!QuarkHosts.IsAccount(new Uri("http://drive-pc.quark.cn/file")), "downgraded scheme");
        True(!QuarkHosts.IsAccount(new Uri("https://example.invalid@drive.quark.cn/file")), "userinfo");
        var cdn = new Uri("https://video.oss-cn-hangzhou.aliyuncs.com/file");
        True(QuarkHosts.IsMedia(cdn) && !QuarkHosts.IsAccount(cdn), "CDN must not receive the account session");
        True(!QuarkHosts.IsMedia(new Uri("https://example.invalid/file")), "unknown CDN");
        return Task.CompletedTask;
    }

    private static async Task LocalSubtitleCues()
    {
        var directory = CreateTempDirectory("subtitles");
        try
        {
            var formats = new Dictionary<string, string>
            {
                [".srt"] = "1\n00:00:01,000 --> 00:00:02,000\n字幕测试\nSubtitle sample\n",
                [".vtt"] = "WEBVTT\n\n00:01.000 --> 00:02.000\n字幕测试\n",
                [".ass"] = "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,字幕测试\n",
                [".ssa"] = "[Events]\nDialogue: Marked=0,0:00:01.00,0:00:02.00,Default,,0,0,0,,字幕测试\n",
            };
            foreach (var (ext, text) in formats)
            {
                var path = Path.Combine(directory, "中文 测试" + ext);
                await File.WriteAllTextAsync(path, text);
                True(SubtitleAlignmentService.HasReadableCues(path), "read " + ext);
                await File.WriteAllTextAsync(path, "invalid --> 00:05.000");
                True(!SubtitleAlignmentService.HasReadableCues(path), "reject corrupt " + ext);
                File.Delete(path);
                True(!SubtitleAlignmentService.HasReadableCues(path), "reject removed " + ext);
            }

            var unsupported = Path.Combine(directory, "text.txt");
            await File.WriteAllTextAsync(unsupported, formats[".srt"]);
            True(!SubtitleAlignmentService.HasReadableCues(unsupported), "unsupported file type");
        }
        finally
        {
            TryDelete(directory);
        }
    }

    private static Task ParseShares()
    {
        var share = CloudShare.Parse("分享 https://pan.quark.cn/s/AbC。提取码：0001");
        True(share?.Id == "AbC" && share.Password == "0001", "pasted share and passcode");
        True(CloudShare.Parse("https://pan.quark.cn/s/xyz?pwd=abc1")?.Password == "abc1", "query passcode");
        True(CloudShare.Parse("https://pan.quark.cn.other.example/s/XYZ") is null, "lookalike suffix");
        True(CloudShare.Parse("https://example.org/?q=https://pan.quark.cn/s/xyz") is null, "embedded link");
        True(CloudShare.Parse("http://pan.quark.cn/s/xyz") is null, "insecure scheme");
        var links = CloudShare.ParseSearchResults("""
            {"merged_by_type":{
                "other":[{"url":"https://pan.quark.cn/s/ignore"}],
                "quark":[null,{"url":"https://example.invalid/s/x"},
                  {"url":"https://pan.quark.cn/s/abc?pwd=1234","note":"Example"},
                  {"url":"https://pan.quark.cn/s/abc"},
                  {"url":"https://pan.quark.cn/s/ABC"}]
            }}
            """);
        Equal(2, links.Count, "unique case-sensitive share IDs");
        True(links[0].Password == "1234" && links[0].Url == "https://pan.quark.cn/s/abc", "normalized URL");
        return Task.CompletedTask;
    }

    private static Task ReadQuarkMedia()
    {
        using var document = System.Text.Json.JsonDocument.Parse("""
            {"data":[{"file_name":"clip.mp4","download_url":"https://drive.quark.cn/f","size":"9876543210"}]}
            """);
        True(QuarkAccountService.TryReadDownload(document.RootElement, out _, out var name, out var size),
            "valid provider response");
        Equal("clip.mp4", name, "media name");
        Equal(9876543210L, size, "64-bit file length");
        foreach (var input in new[]
                 {
                     """{"data":[{"download_url":"https://unknown.example/f"}]}""",
                     """{"data":[{"download_url":"http://drive.quark.cn/f"}]}""",
                     """{"data":[null]}""", """{"data":[]}""", "null",
                 })
        {
            using var invalid = System.Text.Json.JsonDocument.Parse(input);
            True(!QuarkAccountService.TryReadDownload(invalid.RootElement, out _, out _, out _), "reject invalid response");
        }
        return Task.CompletedTask;
    }

    private static Task SelectEpisode()
    {
        var ab = new CloudShareFile { Name = "S01E010.mkv", Size = 100 };
        var a = new CloudShareFile { Name = "S01E01.mkv", Size = 10 };
        var chinese = new CloudShareFile { Name = "第04集.mp4", Path = "第2季/" };
        True(CloudShareFile.SelectForPlayback([ab, a], 1, 1) == a, "episode 1 vs 10");
        True(CloudShareFile.SelectForPlayback([ab, a], 1, 2) is null, "no arbitrary episode");
        True(CloudShareFile.SelectForPlayback([chinese], 1, 4) is null, "wrong season");
        True(CloudShareFile.SelectForPlayback([chinese], 2, 4) == chinese, "Chinese file and folder names");
        True(CloudShareFile.SelectForPlayback([a, ab], 0, 0) == ab, "movie prefers largest video");
        return Task.CompletedTask;
    }

    private static async Task RejectsMalformedRanges()
    {
        foreach (var header in new[] { "items 0-1/2", "bytes 0-1/3", "bytes 0-0/2" })
        {
            await using var server = new TestHttpServer((_, _) => Task.FromResult(new TestResponse(
                206, "Partial Content", new Dictionary<string, string> { ["Content-Range"] = header }, [1, 2])));
            await using var stream = new HttpRangeStream(server.Url("/range"), 2, "", "", "test-ua");
            try
            {
                await stream.ReadAsync(new byte[2]);
                throw new Exception("accepted an invalid range: " + header);
            }
            catch (IOException) { }
        }
    }

    private static async Task RefreshExpiredLink()
    {
        var renewals = 0;
        await using var server = new TestHttpServer((request, _) => Task.FromResult(
            request.Target == "/expired"
                ? new TestResponse(403, "Forbidden", new Dictionary<string, string>(), [])
                : RangeResponse(request)));
        var link = new CloudMediaLink(server.Url("/expired"), async token =>
        {
            Interlocked.Increment(ref renewals);
            await Task.Delay(40, token);
            return server.Url("/fresh");
        });
        async Task ReadAt(int offset)
        {
            using var stream = new HttpRangeStream(server.Url("/expired"), Content.Length, "", "", "test-ua", link.RefreshAsync);
            stream.Seek(offset, SeekOrigin.Begin);
            var destination = new byte[512];
            Equal(512, await FillAsync(stream, destination), "bytes read after refresh");
            SequenceEqual(Content.AsSpan(offset, 512), destination, "correct offset after refresh");
        }

        await Task.WhenAll(ReadAt(129), ReadAt(60000));
        Equal(1, renewals, "a single refresh for both streams");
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

    private static async Task LoopbackSeek()
    {
        var reads = 0;
        await using var upstream = new TestHttpServer((request, _) =>
        {
            Interlocked.Increment(ref reads);
            return Task.FromResult(request.Target == "/start"
                ? new TestResponse(302, "Found", new Dictionary<string, string> { ["Location"] = "/media" }, [])
                : RangeResponse(request));
        });
        await using var proxy = new RangeHttpServer(_ => Task.FromResult<Stream>(
            new HttpRangeStream(upstream.Url("/start"), Content.Length, "", "", "test-ua")), Content.Length, "sample.mkv");
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(5) };
        using var head = await http.SendAsync(new HttpRequestMessage(HttpMethod.Head, proxy.Url));
        Equal(200, (int)head.StatusCode, "player probe status");
        Equal((long?)Content.Length, head.Content.Headers.ContentLength, "player probe length");
        Equal(0, reads, "the player probe does not fetch the upstream body");

        using var seek = new HttpRequestMessage(HttpMethod.Get, proxy.Url);
        seek.Headers.Range = new System.Net.Http.Headers.RangeHeaderValue(120000, 125000);
        using var response = await http.SendAsync(seek);
        Equal(206, (int)response.StatusCode, "partial response from loopback");
        var bytes = await response.Content.ReadAsByteArrayAsync();
        SequenceEqual(Content.AsSpan(120000, 5001), bytes, "loopback seek payload");
        Equal(2, reads, "one upstream redirect and one read");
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

    private static Task CredentialsRoundTrip()
    {
        var directory = CreateTempDirectory("credentials-roundtrip");
        try
        {
            App.StorageRoot = directory;
            const string dummy = "test=round-trip";
            var path = Path.Combine(directory, "quark-session.dat");
            CloudCredentialStore.Save(dummy);
            True(CloudCredentialStore.Get() == dummy, "saved session");
            True(!File.ReadAllText(path).Contains(dummy, StringComparison.Ordinal), "only protected bytes on disk");
            File.WriteAllBytes(path, [1, 2, 3, 4]);
            True(CloudCredentialStore.Get() is null, "invalid storage is not a valid session");
            CloudCredentialStore.Clear();
            True(!File.Exists(path) && CloudCredentialStore.Get() is null, "cleared session is gone");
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
