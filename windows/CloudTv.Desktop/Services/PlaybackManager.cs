namespace CloudTv.Desktop.Services;

/// <summary>
/// Serialises PlaybackSession begin/end across page lifetimes. A new page's
/// BeginAsync waits for the previous session to stop, and EndAsync from a
/// navigated-away page only clears the manager's slot if it still owns it.
/// This is what makes "leave the player page" and "start another source"
/// ordered without async void cleanup races.
/// </summary>
public sealed class PlaybackManager : IAsyncDisposable
{
    private readonly SemaphoreSlim _gate = new(1, 1);
    private PlaybackSession? _current;
    private bool _closed;

    public PlaybackSession? Current => _current;

    public async Task BeginAsync(PlaybackSession session)
    {
        ArgumentNullException.ThrowIfNull(session);
        await _gate.WaitAsync();
        try
        {
            if (_closed)
            {
                throw new ObjectDisposedException(nameof(PlaybackManager));
            }

            while (_current is not null)
            {
                var old = _current;
                _current = null;
                try { await old.StopAsync(); } catch (Exception ex) { App.Log("Playback replace stop failed: " + ex.GetType().Name); }
            }

            _current = session;
        }
        finally
        {
            _gate.Release();
        }
    }

    public async Task EndAsync(PlaybackSession session)
    {
        ArgumentNullException.ThrowIfNull(session);
        await _gate.WaitAsync();
        try
        {
            if (ReferenceEquals(_current, session))
            {
                _current = null;
            }

            try { await session.StopAsync(); } catch (Exception ex) { App.Log("Playback end failed: " + ex.GetType().Name); }
        }
        finally
        {
            _gate.Release();
        }
    }

    /// <summary>Stop the active session and refuse further BeginAsync calls.</summary>
    public async Task StopAllAsync()
    {
        await _gate.WaitAsync();
        try
        {
            _closed = true;
            var current = _current;
            _current = null;
            if (current is not null)
            {
                try { await current.StopAsync(); } catch (Exception ex) { App.Log("Playback shutdown failed: " + ex.GetType().Name); }
            }
        }
        finally
        {
            _gate.Release();
        }
    }

    public async ValueTask DisposeAsync()
    {
        await StopAllAsync();
    }
}
