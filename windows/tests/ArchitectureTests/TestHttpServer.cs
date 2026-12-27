using System.Net;
using System.Net.Sockets;
using System.Text;

namespace ArchitectureTests;

internal sealed record TestRequest(
    string Method,
    string Target,
    IReadOnlyDictionary<string, string> Headers);

internal sealed record TestResponse(
    int Status,
    string Reason,
    IReadOnlyDictionary<string, string> Headers,
    byte[] Body);

/// <summary>
/// A tiny HTTP/1.1 responder for the transport tests (206, 200, 302, 503,
/// delayed bodies). It closes the connection after one response.
/// </summary>
internal sealed class TestHttpServer : IAsyncDisposable
{
    private readonly TcpListener _listener;
    private readonly Func<TestRequest, CancellationToken, Task<TestResponse>> _handler;
    private readonly CancellationTokenSource _stop = new();
    private readonly Task _acceptLoop;

    public TestHttpServer(Func<TestRequest, CancellationToken, Task<TestResponse>> handler)
    {
        _handler = handler;
        _listener = new TcpListener(IPAddress.Loopback, 0);
        _listener.Start();
        Port = ((IPEndPoint)_listener.LocalEndpoint).Port;
        _acceptLoop = Task.Run(AcceptLoopAsync);
    }

    public int Port { get; }

    public string Url(string path) => $"http://127.0.0.1:{Port}{path}";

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
                return;
            }
            catch (SocketException) when (_stop.IsCancellationRequested)
            {
                return;
            }

            _ = Task.Run(() => HandleAsync(client));
        }
    }

    private async Task HandleAsync(TcpClient client)
    {
        using (client)
        {
            try
            {
                await using var network = client.GetStream();
                var head = await ReadHeadAsync(network, _stop.Token);
                if (head is null)
                {
                    return;
                }

                var lines = head.Split("\r\n");
                var requestLine = lines[0].Split(' ');
                var headers = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var line in lines.Skip(1))
                {
                    var colon = line.IndexOf(':');
                    if (colon > 0)
                    {
                        headers[line[..colon].Trim()] = line[(colon + 1)..].Trim();
                    }
                }

                var request = new TestRequest(requestLine[0], requestLine[1], headers);
                var response = await _handler(request, _stop.Token);
                var builder = new StringBuilder()
                    .Append("HTTP/1.1 ").Append(response.Status).Append(' ').Append(response.Reason).Append("\r\n")
                    .Append("Content-Length: ").Append(response.Body.Length).Append("\r\n")
                    .Append("Connection: close\r\n");
                foreach (var (name, value) in response.Headers)
                {
                    builder.Append(name).Append(": ").Append(value).Append("\r\n");
                }

                builder.Append("\r\n");
                await network.WriteAsync(Encoding.ASCII.GetBytes(builder.ToString()), _stop.Token);
                await network.WriteAsync(response.Body, _stop.Token);
                await network.FlushAsync(_stop.Token);
            }
            catch (OperationCanceledException)
            {
            }
            catch (IOException)
            {
            }
            catch (SocketException)
            {
            }
        }
    }

    private static async Task<string?> ReadHeadAsync(NetworkStream network, CancellationToken token)
    {
        var accumulated = new MemoryStream();
        var buffer = new byte[4096];
        while (accumulated.Length < 64 * 1024)
        {
            var read = await network.ReadAsync(buffer, token);
            if (read == 0)
            {
                return null;
            }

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

    public async ValueTask DisposeAsync()
    {
        _stop.Cancel();
        _listener.Stop();
        try
        {
            await _acceptLoop;
        }
        catch
        {
        }

        _stop.Dispose();
    }
}
