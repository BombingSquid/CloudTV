using System.Collections.Concurrent;
using System.IO.Pipes;
using System.Text;
using System.Text.Json;

namespace CloudTv.Desktop.Services;

/// <summary>JSON IPC client for a local mpv process (--input-ipc-server).</summary>
public sealed class MpvIpcClient : IAsyncDisposable
{
    private readonly NamedPipeClientStream _pipe;
    private readonly StreamReader _reader;
    private readonly StreamWriter _writer;
    private readonly ConcurrentDictionary<int, TaskCompletionSource<JsonElement>> _pending = new();
    private readonly CancellationTokenSource _cts = new();
    private readonly SemaphoreSlim _writeGate = new(1, 1);
    private int _nextId;
    private readonly Task _readLoop;
    private volatile bool _closed;

    private MpvIpcClient(NamedPipeClientStream pipe)
    {
        _pipe = pipe;
        _reader = new StreamReader(pipe, new UTF8Encoding(false), false, 4096, leaveOpen: true);
        _writer = new StreamWriter(pipe, new UTF8Encoding(false), 4096, leaveOpen: true)
        {
            AutoFlush = true,
            NewLine = "\n",
        };
        _readLoop = Task.Run(ReadLoopAsync);
    }

    public static async Task<MpvIpcClient> ConnectAsync(string pipeName, TimeSpan timeout, CancellationToken token)
    {
        var deadline = DateTime.UtcNow + timeout;
        Exception? lastError = null;
        while (DateTime.UtcNow < deadline)
        {
            token.ThrowIfCancellationRequested();
            var pipe = new NamedPipeClientStream(
                ".",
                pipeName,
                PipeDirection.InOut,
                PipeOptions.Asynchronous | PipeOptions.CurrentUserOnly);
            try
            {
                using var attempt = CancellationTokenSource.CreateLinkedTokenSource(token);
                attempt.CancelAfter(TimeSpan.FromMilliseconds(400));
                await pipe.ConnectAsync(attempt.Token);
                return new MpvIpcClient(pipe);
            }
            catch (Exception ex) when (ex is TimeoutException or IOException or UnauthorizedAccessException or OperationCanceledException)
            {
                await pipe.DisposeAsync();
                lastError = ex;
                if (token.IsCancellationRequested)
                {
                    throw new OperationCanceledException(token);
                }

                await Task.Delay(150, token);
            }
        }

        throw new TimeoutException("连接 mpv 的 IPC 管道超时。" + (lastError is null ? "" : " " + lastError.Message));
    }

    public static bool IsSuccess(JsonElement response) =>
        !response.TryGetProperty("error", out var error) ||
        error.ValueKind != JsonValueKind.String ||
        error.GetString() == "success";

    public async Task<JsonElement> RequestAsync(object?[] command, CancellationToken token = default)
    {
        if (_closed)
        {
            throw new IOException("mpv IPC 连接已关闭。");
        }

        var id = Interlocked.Increment(ref _nextId);
        var tcs = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        _pending[id] = tcs;
        if (_closed)
        {
            _pending.TryRemove(id, out _);
            throw new IOException("mpv IPC 连接已关闭。");
        }

        var json = JsonSerializer.Serialize(new Dictionary<string, object?>
        {
            ["command"] = command,
            ["request_id"] = id,
        });

        try
        {
            await _writeGate.WaitAsync(token);
            try
            {
                await _writer.WriteLineAsync(json.AsMemory(), token);
            }
            finally
            {
                _writeGate.Release();
            }

            return await tcs.Task.WaitAsync(TimeSpan.FromSeconds(5), token);
        }
        catch
        {
            _pending.TryRemove(id, out _);
            throw;
        }
    }

    public async Task<bool> CommandAsync(params object?[] command)
    {
        try
        {
            var response = await RequestAsync(command);
            return IsSuccess(response);
        }
        catch
        {
            return false;
        }
    }

    public async Task<JsonElement?> GetPropertyAsync(string name, CancellationToken token = default)
    {
        var response = await RequestAsync(["get_property", name], token);
        if (!IsSuccess(response) || !response.TryGetProperty("data", out var data))
        {
            return null;
        }

        return data;
    }

    private async Task ReadLoopAsync()
    {
        try
        {
            while (!_cts.IsCancellationRequested)
            {
                var line = await _reader.ReadLineAsync(_cts.Token);
                if (line is null)
                {
                    break;
                }

                try
                {
                    using var document = JsonDocument.Parse(line);
                    var root = document.RootElement;
                    if (root.TryGetProperty("request_id", out var idElement) &&
                        idElement.TryGetInt32(out var id) &&
                        _pending.TryRemove(id, out var pending))
                    {
                        pending.TrySetResult(root.Clone());
                    }
                }
                catch (JsonException)
                {
                    // mpv can emit non-JSON diagnostics on the IPC stream in unusual cases.
                }
            }
        }
        catch (OperationCanceledException) { }
        catch (IOException) { }
        catch (ObjectDisposedException) { }
        finally
        {
            _closed = true;
            foreach (var pending in _pending.Values)
            {
                pending.TrySetException(new IOException("mpv IPC 连接已关闭。"));
            }

            _pending.Clear();
        }
    }

    public async ValueTask DisposeAsync()
    {
        _cts.Cancel();
        try { await _pipe.DisposeAsync(); } catch { }
        try { await _readLoop.WaitAsync(TimeSpan.FromSeconds(1)); } catch { }
        _writer.Dispose();
        _reader.Dispose();
        _writeGate.Dispose();
        _cts.Dispose();
    }
}
