using System.Security.Cryptography;
using System.Text;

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
        var hash = Convert.ToHexString(
            SHA256.HashData(Encoding.UTF8.GetBytes(profileScope)))[..20];
        var mutex = new Mutex(initiallyOwned: true, @"Local\CloudTV.Windows." + hash, out var created);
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
