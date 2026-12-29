using TorrentSharp.Wrap;
using TorrentSharp.Wrap.Enums;

namespace CloudTv.Desktop.Services;

internal enum TorrentReaderKind
{
    /// <summary>The mpv playback connection (large, open-ended range).</summary>
    Playback,

    /// <summary>A small container-index / tail probe. Never moves the window.</summary>
    Probe,

    /// <summary>Subtitle-alignment audio extraction. Never moves the window.</summary>
    Background,
}

/// <summary>
/// Restricts libtorrent's active fetch to a small band around the main playback
/// cursor. Unlike the old single-cursor PieceWindowPriority, this tracks every
/// HTTP range reader separately:
///
///  - a seek or a second mpv read is a separate reader; only Playback readers
///    vote for the window, by most recent read activity;
///  - tail/index probes (small ranges) and the background audio-alignment
///    server cannot drag the window away from the film;
///  - releasing a reader lets the next Playback reader take over its cursor;
///  - all state and SetPiecePriority calls are serialised by one lock, because
///    mpv's head, tail and old seek connections call Report concurrently.
///
/// Out-of-window reads are still possible: OpenFileStream sets a per-piece
/// deadline for them, which is how tail probes worked before. They just no
/// longer rewrite the global window.
/// </summary>
internal sealed class TorrentReadScheduler
{
    private readonly TorrentManager _manager;
    private readonly int _fileIndex;
    private readonly int _firstPiece;
    private readonly int _lastPiece;
    private readonly int _windowPieces;
    private readonly long _fileSize;
    private readonly object _gate = new();
    private readonly Dictionary<long, Reader> _readers = new();
    private long _nextReaderId;
    private int _windowStart = -1;

    private sealed class Reader
    {
        public required TorrentReaderKind Kind { get; init; }
        public long Position { get; set; }
        public long LastActivity { get; set; }
    }

    public TorrentReadScheduler(
        TorrentManager manager,
        int fileIndex,
        int firstPiece,
        int lastPiece,
        long fileSize)
    {
        _manager = manager;
        _fileIndex = fileIndex;
        _firstPiece = firstPiece;
        _lastPiece = Math.Max(firstPiece, lastPiece);
        _fileSize = Math.Max(1, fileSize);
        var pieceCount = _lastPiece - _firstPiece + 1;
        var averagePieceSize = Math.Max(1L, _fileSize / Math.Max(1, pieceCount));
        var fromBytes = (int)Math.Ceiling(12 * 1024 * 1024 / (double)averagePieceSize);
        _windowPieces = Math.Clamp(fromBytes, 2, Math.Max(2, Math.Min(24, pieceCount)));

        lock (_gate)
        {
            try
            {
                ApplyWindowLocked(_firstPiece);
            }
            catch (Exception ex)
            {
                App.Log("TorrentReadScheduler init failed: " + ex.GetType().Name);
            }
        }
    }

    public int WindowPieces
    {
        get
        {
            lock (_gate)
            {
                return _windowPieces;
            }
        }
    }

    public long Register(RangeRequest range, TorrentReaderKind kind)
    {
        lock (_gate)
        {
            var id = ++_nextReaderId;
            _readers[id] = new Reader
            {
                Kind = kind,
                Position = range.Start,
                LastActivity = Environment.TickCount64,
            };

            if (kind == TorrentReaderKind.Playback)
            {
                try
                {
                    MoveWindowToPositionLocked(range.Start);
                }
                catch (Exception ex)
                {
                    App.Log("TorrentReadScheduler register failed: " + ex.GetType().Name);
                }
            }

            return id;
        }
    }

    /// <summary>Called after every successful read from a reader's stream.</summary>
    public void Report(long readerId, long position)
    {
        try
        {
            lock (_gate)
            {
                if (!_readers.TryGetValue(readerId, out var reader))
                {
                    return;
                }

                reader.Position = position;
                reader.LastActivity = Environment.TickCount64;
                if (reader.Kind != TorrentReaderKind.Playback || !IsPrimaryLocked(reader))
                {
                    return;
                }

                MoveWindowToPositionLocked(position);
            }
        }
        catch (Exception ex)
        {
            // Priority hints must never break playback.
            App.Log("TorrentReadScheduler report failed: " + ex.GetType().Name);
        }
    }

    public void Release(long readerId)
    {
        lock (_gate)
        {
            if (!_readers.Remove(readerId, out var reader) ||
                reader.Kind != TorrentReaderKind.Playback)
            {
                return;
            }

            var primary = FindPrimaryLocked();
            if (primary is not null)
            {
                try
                {
                    MoveWindowToPositionLocked(primary.Position);
                }
                catch (Exception ex)
                {
                    App.Log("TorrentReadScheduler release failed: " + ex.GetType().Name);
                }
            }
        }
    }

    private bool IsPrimaryLocked(Reader candidate)
    {
        var primary = FindPrimaryLocked();
        return ReferenceEquals(primary, candidate);
    }

    /// <summary>The Playback reader whose last read was the most recent.</summary>
    private Reader? FindPrimaryLocked()
    {
        Reader? best = null;
        foreach (var reader in _readers.Values)
        {
            if (reader.Kind != TorrentReaderKind.Playback)
            {
                continue;
            }

            if (best is null || reader.LastActivity > best.LastActivity ||
                (reader.LastActivity == best.LastActivity && reader.GetHashCode() > best.GetHashCode()))
            {
                best = reader;
            }
        }

        return best;
    }

    private void MoveWindowToPositionLocked(long position)
    {
        var piece = MapPieceLocked(position);
        if (piece < _firstPiece || piece > _lastPiece)
        {
            return;
        }

        if (_windowStart >= 0 && piece >= _windowStart && piece < _windowStart + _windowPieces)
        {
            return;
        }

        var newStart = Math.Min(piece, _lastPiece - _windowPieces + 1);
        newStart = Math.Max(_firstPiece, newStart);
        if (newStart == _windowStart)
        {
            return;
        }

        ApplyWindowLocked(newStart);
    }

    private int MapPieceLocked(long position)
    {
        if (position < 0)
        {
            position = 0;
        }

        if (position >= _fileSize)
        {
            position = _fileSize - 1;
        }

        return _manager.MapFileRange(_fileIndex, position, 1).Piece;
    }

    private void ApplyWindowLocked(int newStart)
    {
        var oldStart = _windowStart;
        var newEnd = Math.Min(_lastPiece, newStart + _windowPieces - 1);

        if (oldStart < 0)
        {
            var priorities = new FileDownloadPriority[_manager.PieceCount];
            for (var i = 0; i < priorities.Length; i++)
            {
                priorities[i] = i >= newStart && i <= newEnd
                    ? FileDownloadPriority.High
                    : FileDownloadPriority.DoNotDownload;
            }

            _manager.SetPiecePriorities(priorities);
            _windowStart = newStart;
            App.Log($"TorrentReadScheduler window={newStart}-{newEnd} ({_windowPieces} pieces)");
            return;
        }

        for (var i = newStart; i <= newEnd; i++)
        {
            if (i < oldStart || i >= oldStart + _windowPieces)
            {
                _manager.SetPiecePriority(i, FileDownloadPriority.High);
            }
        }

        var oldEnd = Math.Min(_lastPiece, oldStart + _windowPieces - 1);
        for (var i = oldStart; i <= oldEnd; i++)
        {
            if (i < newStart || i > newEnd)
            {
                _manager.SetPiecePriority(i, FileDownloadPriority.DoNotDownload);
            }
        }

        _windowStart = newStart;
        App.Log($"TorrentReadScheduler window={newStart}-{newEnd}");
    }
}

/// <summary>Pass-through stream that reports read positions and releases its scheduler reader.</summary>
internal sealed class PositionTrackingStream : Stream
{
    private readonly Stream _inner;
    private readonly Action<long> _onRead;
    private readonly Action? _onDispose;
    private int _disposed;

    public PositionTrackingStream(Stream inner, Action<long> onRead, Action? onDispose = null)
    {
        _inner = inner;
        _onRead = onRead;
        _onDispose = onDispose;
    }

    public override bool CanRead => _inner.CanRead;
    public override bool CanSeek => _inner.CanSeek;
    public override bool CanWrite => false;
    public override long Length => _inner.Length;
    public override long Position
    {
        get => _inner.Position;
        set => _inner.Position = value;
    }

    public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
    {
        var read = await _inner.ReadAsync(buffer, cancellationToken);
        if (read > 0)
        {
            _onRead(_inner.Position);
        }

        return read;
    }

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancellationToken) =>
        ReadAsync(buffer.AsMemory(offset, count), cancellationToken).AsTask();

    public override int Read(byte[] buffer, int offset, int count)
    {
        var read = _inner.Read(buffer, offset, count);
        if (read > 0)
        {
            _onRead(_inner.Position);
        }

        return read;
    }

    public override long Seek(long offset, SeekOrigin origin) => _inner.Seek(offset, origin);
    public override void Flush() => _inner.Flush();
    public override void SetLength(long value) => throw new NotSupportedException();
    public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

    private void NotifyDisposed()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
        {
            return;
        }

        try { _onDispose?.Invoke(); } catch (Exception ex) { App.Log("PositionTrackingStream dispose callback: " + ex.GetType().Name); }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            NotifyDisposed();
            _inner.Dispose();
        }

        base.Dispose(disposing);
    }

    public override async ValueTask DisposeAsync()
    {
        NotifyDisposed();
        await _inner.DisposeAsync();
        await base.DisposeAsync();
    }
}
