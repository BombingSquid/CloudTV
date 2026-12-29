using System.Net;
using System.Net.Http.Headers;

namespace CloudTv.Desktop.Services;

/// <summary>
/// A seekable Stream backed by HTTP Range requests (with Quark session
/// headers). It lets mpv read a cloud download URL from the localhost
/// RangeHttpServer, avoiding mpv/curl's TLS and signed-URL quirks.
///
/// The stream keeps one upstream response alive and reads a read-ahead window
/// (4 MiB) from it, so the RangeHttpServer's 64 KiB copy loop no longer turns
/// into one CDN request per 64 KiB. A seek drops the old response and starts a
/// new range request.
///
/// Protocol rules that matter for correctness:
///  - a 206 response must describe the range we asked for; a 200 is only
///    accepted at file offset 0 (at any other offset it would splice the file
///    header into the middle);
///  - cookies and referer are only attached to the provider's own site after
///    redirects, never to an unrelated host;
///  - transient HTTP failures are retried from the same file offset.
/// </summary>
public sealed class HttpRangeStream : Stream
{
    private const int MaxRedirects = 5;
    private const int MaxAttempts = 3;
    private const long ReadAheadBytes = 4L * 1024 * 1024;
    private static readonly TimeSpan RequestTimeout = TimeSpan.FromSeconds(30);
    private static readonly TimeSpan RetryDelay = TimeSpan.FromMilliseconds(350);

    private static readonly HttpClient Http = new(
        new SocketsHttpHandler
        {
            AutomaticDecompression = DecompressionMethods.None,
            AllowAutoRedirect = false,
            UseCookies = false,
            ConnectTimeout = TimeSpan.FromSeconds(15),
            PooledConnectionIdleTimeout = TimeSpan.FromMinutes(2),
        })
    {
        Timeout = Timeout.InfiniteTimeSpan,
    };

    private string _url;
    private readonly Func<string, CancellationToken, Task<string>>? _refreshUrl;
    private readonly string _cookie;
    private readonly string _referer;
    private readonly string _userAgent;
    private long _position;
    private ActiveRange? _active;
    private bool _disposed;

    public HttpRangeStream(
        string url,
        long length,
        string cookie,
        string referer,
        string userAgent,
        Func<string, CancellationToken, Task<string>>? refreshUrl = null)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) ||
            (uri.Scheme is not ("http" or "https") || (cookie.Length != 0 && !QuarkHosts.IsMedia(uri))))
        {
            throw new ArgumentException("播放地址不是有效的 HTTP(S) URL。", nameof(url));
        }

        if (length <= 0)
        {
            throw new ArgumentOutOfRangeException(nameof(length), "文件长度必须大于 0。");
        }

        _url = url;
        Length = length;
        _cookie = cookie;
        _referer = referer;
        _userAgent = userAgent;
        _refreshUrl = refreshUrl;
    }

    public override bool CanRead => true;
    public override bool CanSeek => true;
    public override bool CanWrite => false;
    public override long Length { get; }

    public override long Position
    {
        get => _position;
        set
        {
            var clamped = Math.Clamp(value, 0, Length);
            if (clamped != _position)
            {
                DisposeActive();
                _position = clamped;
            }
        }
    }

    public override int Read(byte[] buffer, int offset, int count) =>
        ReadAsync(buffer.AsMemory(offset, count)).AsTask().GetAwaiter().GetResult();

    public override async ValueTask<int> ReadAsync(
        Memory<byte> buffer,
        CancellationToken cancellationToken = default)
    {
        ObjectDisposedException.ThrowIf(_disposed, this);
        if (_position >= Length || buffer.Length == 0)
        {
            return 0;
        }

        Exception? lastError = null;
        for (var attempt = 1; attempt <= MaxAttempts; attempt++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            try
            {
                return await ReadFromActiveAsync(buffer, cancellationToken).ConfigureAwait(false);
            }
            catch (TransientRangeException ex)
            {
                DisposeActive();
                lastError = ex;
                if (attempt == MaxAttempts)
                {
                    break;
                }

                App.Log($"HttpRangeStream retry {attempt}/{MaxAttempts} at {_position}: {ex.GetType().Name}");
                await Task.Delay(RetryDelay * attempt, cancellationToken).ConfigureAwait(false);
            }
            catch
            {
                DisposeActive();
                throw;
            }
        }

        throw new IOException("网盘下载地址多次请求失败：" + (lastError?.Message ?? "未知错误"), lastError);
    }

    private async Task<int> ReadFromActiveAsync(Memory<byte> buffer, CancellationToken cancellationToken)
    {
        var active = _active;
        if (active is null || _position < active.Start || _position >= active.EndExclusive)
        {
            DisposeActive();
            active = await OpenActiveAsync(cancellationToken).ConfigureAwait(false);
            _active = active;
        }

        var toRead = (int)Math.Min(buffer.Length, active.EndExclusive - _position);
        int read;
        using (var readCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken))
        {
            readCts.CancelAfter(RequestTimeout);
            try
            {
                read = await active.Stream.ReadAsync(buffer[..toRead], readCts.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException ex) when (!cancellationToken.IsCancellationRequested)
            {
                throw new TransientRangeException("读取网盘响应超时。", ex);
            }
            catch (IOException ex)
            {
                throw new TransientRangeException("读取网盘响应中断：" + ex.Message, ex);
            }
        }

        if (read == 0)
        {
            throw new TransientRangeException("网盘 CDN 响应提前结束。");
        }

        _position += read;
        if (_position >= active.EndExclusive)
        {
            DisposeActive();
        }

        return read;
    }

    private async Task<ActiveRange> OpenActiveAsync(CancellationToken cancellationToken)
    {
        var start = _position;
        var requestEnd = Math.Min(Length - 1, start + ReadAheadBytes - 1);
        var url = _url;
        var refreshed = false;
        for (var hop = 0; hop <= MaxRedirects; hop++)
        {
            if (!Uri.TryCreate(url, UriKind.Absolute, out var uri) ||
                uri.Scheme is not ("http" or "https") || (_cookie.Length != 0 && !QuarkHosts.IsMedia(uri)))
            {
                throw new IOException("网盘下载地址重定向到了不支持的 URL。");
            }

            using var attemptCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            attemptCts.CancelAfter(RequestTimeout);
            using var request = new HttpRequestMessage(HttpMethod.Get, uri);
            request.Headers.Range = new RangeHeaderValue(start, requestEnd);
            request.Headers.TryAddWithoutValidation("User-Agent", _userAgent);
            if (QuarkHosts.IsAccount(uri))
            {
                if (!string.IsNullOrEmpty(_referer))
                {
                    request.Headers.TryAddWithoutValidation("Referer", _referer);
                }

                if (!string.IsNullOrEmpty(_cookie))
                {
                    request.Headers.TryAddWithoutValidation("Cookie", _cookie);
                }
            }

            HttpResponseMessage response;
            try
            {
                response = await Http.SendAsync(
                    request, HttpCompletionOption.ResponseHeadersRead, attemptCts.Token).ConfigureAwait(false);
            }
            catch (HttpRequestException ex)
            {
                throw new TransientRangeException("HTTP 请求失败：" + ex.Message, ex);
            }
            catch (OperationCanceledException ex) when (!cancellationToken.IsCancellationRequested)
            {
                throw new TransientRangeException("HTTP 请求超时。", ex);
            }
            catch (IOException ex)
            {
                throw new TransientRangeException("HTTP 连接失败：" + ex.Message, ex);
            }

            if (response.StatusCode is HttpStatusCode.MovedPermanently or HttpStatusCode.Found or
                HttpStatusCode.SeeOther or HttpStatusCode.TemporaryRedirect or HttpStatusCode.PermanentRedirect)
            {
                try
                {
                    if (hop == MaxRedirects)
                    {
                        throw new IOException("网盘下载地址重定向次数过多。");
                    }

                    if (response.Headers.Location is not { } location)
                    {
                        throw new IOException("网盘下载地址返回了没有 Location 的重定向。");
                    }

                    var next = new Uri(uri, location);
                    if (next.Scheme is not ("http" or "https"))
                    {
                        throw new IOException("网盘下载地址重定向到了不支持的 URL。");
                    }

                    if (uri.Scheme == Uri.UriSchemeHttps && next.Scheme == Uri.UriSchemeHttp)
                    {
                        throw new IOException("网盘下载地址试图从 HTTPS 降级到 HTTP。");
                    }

                    url = next.AbsoluteUri;
                }
                finally
                {
                    response.Dispose();
                }

                continue;
            }

            var transferred = false;
            try
            {
                if (response.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden &&
                    _refreshUrl is not null && !refreshed)
                {
                    refreshed = true;
                    _url = url = await _refreshUrl(_url, cancellationToken).ConfigureAwait(false);
                    continue;
                }

                if (response.StatusCode == HttpStatusCode.RequestedRangeNotSatisfiable)
                {
                    throw new IOException("网盘 CDN 返回 HTTP 416：请求范围超出文件长度。");
                }

                if (response.StatusCode is HttpStatusCode.TooManyRequests ||
                    (int)response.StatusCode >= 500 ||
                    response.StatusCode == HttpStatusCode.RequestTimeout)
                {
                    throw new TransientRangeException($"网盘 CDN 返回 HTTP {(int)response.StatusCode}。");
                }

                long endExclusive;
                if (response.StatusCode == HttpStatusCode.PartialContent)
                {
                    var range = response.Content.Headers.ContentRange;
                    if (range is null || !range.Unit.Equals("bytes", StringComparison.OrdinalIgnoreCase) ||
                        !range.HasRange || range.From != start ||
                        range.To is null || range.To < start || range.To > requestEnd)
                    {
                        throw new IOException(
                            $"网盘 CDN 返回的 Content-Range 与请求不符（请求 {start}-{requestEnd}）。");
                    }

                    if (range.Length is { } total && total != Length)
                    {
                        throw new IOException("网盘 CDN 返回的文件长度与片源记录不一致。");
                    }

                    endExclusive = range.To.Value + 1;
                    if (response.Content.Headers.ContentLength is { } bytes && bytes != endExclusive - start)
                    {
                        throw new IOException("网盘 CDN 返回的分段长度不正确。");
                    }
                }
                else if (response.StatusCode == HttpStatusCode.OK)
                {
                    if (start != 0)
                    {
                        throw new IOException("网盘 CDN 忽略了 Range 请求并返回 200，无法从文件中间读取。");
                    }

                    if (response.Content.Headers.ContentLength is { } contentLength && contentLength != Length)
                    {
                        throw new IOException("网盘 CDN 返回的文件长度与片源记录不一致。");
                    }

                    endExclusive = Length;
                }
                else
                {
                    throw new IOException($"网盘 CDN 返回 HTTP {(int)response.StatusCode}。");
                }

                Stream network;
                try
                {
                    network = await response.Content.ReadAsStreamAsync(attemptCts.Token).ConfigureAwait(false);
                }
                catch (HttpRequestException ex)
                {
                    throw new TransientRangeException("读取网盘响应失败：" + ex.Message, ex);
                }
                catch (OperationCanceledException ex) when (!cancellationToken.IsCancellationRequested)
                {
                    throw new TransientRangeException("读取网盘响应超时。", ex);
                }

                var active = new ActiveRange(response, network, start, endExclusive);
                transferred = true;
                return active;
            }
            finally
            {
                if (!transferred)
                {
                    response.Dispose();
                }
            }
        }

        throw new IOException("网盘下载地址重定向次数过多。");
    }

    public override long Seek(long offset, SeekOrigin origin)
    {
        var target = origin switch
        {
            SeekOrigin.Begin => offset,
            SeekOrigin.Current => _position + offset,
            SeekOrigin.End => Length + offset,
            _ => throw new ArgumentOutOfRangeException(nameof(origin)),
        };
        var clamped = Math.Clamp(target, 0, Length);
        if (clamped != _position)
        {
            DisposeActive();
            _position = clamped;
        }

        return _position;
    }

    public override void Flush()
    {
    }

    public override void SetLength(long value) => throw new NotSupportedException();

    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    private void DisposeActive()
    {
        var active = _active;
        _active = null;
        active?.Dispose();
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            _disposed = true;
            DisposeActive();
        }

        base.Dispose(disposing);
    }

    private sealed class ActiveRange : IDisposable
    {
        private readonly HttpResponseMessage _response;
        private bool _disposed;

        public ActiveRange(HttpResponseMessage response, Stream stream, long start, long endExclusive)
        {
            _response = response;
            Stream = stream;
            Start = start;
            EndExclusive = endExclusive;
        }

        public Stream Stream { get; }
        public long Start { get; }
        public long EndExclusive { get; }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }

            _disposed = true;
            try { Stream.Dispose(); } catch { }
            _response.Dispose();
        }
    }

    private sealed class TransientRangeException : IOException
    {
        public TransientRangeException(string message, Exception? inner = null) : base(message, inner)
        {
        }
    }
}
