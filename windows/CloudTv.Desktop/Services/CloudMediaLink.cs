namespace CloudTv.Desktop.Services;

/// <summary>Concurrent seeks hitting an expired link share a single replacement request.</summary>
internal sealed class CloudMediaLink(string url, Func<CancellationToken, Task<string>> renew)
{
    private readonly SemaphoreSlim _gate = new(1, 1);
    private volatile string _current = url;
    public string Current => _current;

    public async Task<string> RefreshAsync(string expired, CancellationToken token)
    {
        await _gate.WaitAsync(token).ConfigureAwait(false);
        try
        {
            if (expired == _current)
            {
                _current = await renew(token).ConfigureAwait(false);
            }

            return _current;
        }
        finally
        {
            _gate.Release();
        }
    }
}
