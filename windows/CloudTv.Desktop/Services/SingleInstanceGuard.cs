namespace CloudTv.Desktop.Services;

/// <summary>
/// One CloudTV per profile. The mutex lives for the whole process lifetime;
/// the OS releases it if the process crashes, so there is no stale lock file.
/// </summary>
internal sealed class SingleInstanceGuard : IDisposable
{
    private readonly Mutex _mutex;
    private int _disposed;

    private SingleInstanceGuard(Mutex mutex)
    {
        _mutex = mutex;
    }

    public static SingleInstanceGuard? TryAcquire(string profileScope)
    {
        // Also checked by installer/CloudTV.nsi before copying or removing files.
        var mutex = new Mutex(initiallyOwned: true, @"Local\CloudTV.Windows." + profileScope, out var created);
        if (created)
        {
            return new SingleInstanceGuard(mutex);
        }

        mutex.Dispose();
        return null;
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
        {
            return;
        }

        try
        {
            _mutex.ReleaseMutex();
        }
        catch (ApplicationException)
        {
            // Not owned any more (for example released during shutdown).
        }

        _mutex.Dispose();
    }
}
