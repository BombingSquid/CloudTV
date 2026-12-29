using System.Text.Encodings.Web;
using System.Text.Json;
using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Owns state.json. Mutations happen on the UI thread; Save() snapshots the
/// state into a JSON string there (cheap), then one background writer
/// debounces and atomically replaces the file. A previous valid copy is kept
/// as state.json.bak and a corrupt primary is preserved before falling back.
/// Call FlushAsync during shutdown to wait for the pending write.
/// </summary>
public sealed class LocalStore
{
    private const int CurrentSchemaVersion = 1;

    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web)
    {
        WriteIndented = true,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    private readonly string _file;
    private readonly string _temp;
    private readonly string _backup;
    private readonly object _writeGate = new();
    private string? _pendingJson;
    private bool _writerRunning;
    private Task _writerTask = Task.CompletedTask;

    public LocalStore(string directory)
    {
        Directory.CreateDirectory(directory);
        _file = Path.Combine(directory, "state.json");
        _temp = _file + ".tmp";
        _backup = _file + ".bak";
        Load();
    }

    public AppState State { get; private set; } = new();
    public event Action? Changed;

    public bool IsFavorite(string id) => State.Favorites.Contains(id, StringComparer.OrdinalIgnoreCase);

    public bool ToggleFavorite(string id)
    {
        if (!State.Favorites.Remove(id))
        {
            State.Favorites.Insert(0, id);
        }

        Save();
        return State.Favorites.Contains(id, StringComparer.OrdinalIgnoreCase);
    }

    public void RecordPlayback(HistoryRecord entry)
    {
        // One row per episode. Watching S01E02 must not erase S01E01's place.
        State.History.RemoveAll(record =>
            record.MediaId.Equals(entry.MediaId, StringComparison.OrdinalIgnoreCase) &&
            record.Season == entry.Season &&
            record.Episode == entry.Episode);
        State.History.Insert(0, entry);
        if (State.History.Count > 30)
        {
            State.History.RemoveRange(30, State.History.Count - 30);
        }

        Save();
    }

    public void UpdatePlaybackProgress(string mediaId, int season, int episode, double position, double duration)
    {
        var record = State.History.FirstOrDefault(item =>
            item.MediaId.Equals(mediaId, StringComparison.OrdinalIgnoreCase) &&
            item.Season == season && item.Episode == episode);
        if (record is null ||
            (Math.Abs(record.PositionSeconds - position) < 0.2 &&
             Math.Abs(record.DurationSeconds - duration) < 0.2))
        {
            return;
        }

        record.PositionSeconds = position;
        record.DurationSeconds = duration;
        Save();
    }

    public bool RemoveHistory(HistoryRecord entry)
    {
        if (!State.History.Remove(entry))
        {
            return false;
        }

        Save();
        return true;
    }

    public void ClearHistory()
    {
        State.History.Clear();
        Save();
    }

    /// <summary>Snapshot the state and wake the single background writer.</summary>
    public void Save()
    {
        string json;
        try
        {
            json = JsonSerializer.Serialize(State, JsonOptions);
        }
        catch (Exception ex)
        {
            App.Log("State serialize failed: " + ex.GetType().Name);
            return;
        }

        lock (_writeGate)
        {
            _pendingJson = json;
            if (!_writerRunning)
            {
                _writerRunning = true;
                _writerTask = Task.Run(WriteLoopAsync);
            }
        }

        Changed?.Invoke();
    }

    /// <summary>Persist the latest state and wait for the writer (bounded by the caller).</summary>
    public async Task FlushAsync()
    {
        Save();
        while (true)
        {
            Task writer;
            lock (_writeGate)
            {
                writer = _writerTask;
                if (writer.IsCompleted && _pendingJson is null && !_writerRunning)
                {
                    return;
                }
            }

            await writer.ConfigureAwait(true);
        }
    }

    private async Task WriteLoopAsync()
    {
        try
        {
            while (true)
            {
                lock (_writeGate)
                {
                    if (_pendingJson is null)
                    {
                        _writerRunning = false;
                        return;
                    }
                }

                // Coalesce slider drags / rapid toggles into one write.
                await Task.Delay(120).ConfigureAwait(false);

                string json;
                lock (_writeGate)
                {
                    if (_pendingJson is null)
                    {
                        _writerRunning = false;
                        return;
                    }

                    json = _pendingJson;
                    _pendingJson = null;
                }

                try
                {
                    await WriteAtomicallyAsync(json).ConfigureAwait(false);
                }
                catch (Exception ex)
                {
                    App.Log("State save failed: " + ex.GetType().Name);
                }
            }
        }
        finally
        {
            lock (_writeGate)
            {
                if (_pendingJson is null)
                {
                    _writerRunning = false;
                }
            }
        }
    }

    private async Task WriteAtomicallyAsync(string json)
    {
        var bytes = new System.Text.UTF8Encoding(encoderShouldEmitUTF8Identifier: false).GetBytes(json);
        await File.WriteAllBytesAsync(_temp, bytes).ConfigureAwait(false);
        try
        {
            if (File.Exists(_file))
            {
                File.Replace(_temp, _file, _backup, ignoreMetadataErrors: true);
            }
            else
            {
                File.Move(_temp, _file);
            }
        }
        catch (Exception ex) when (ex is IOException or PlatformNotSupportedException or UnauthorizedAccessException)
        {
            // File.Replace is not supported by every filesystem; worse, the
            // primary may be read-only. Never swallow the write silently.
            if (File.Exists(_file))
            {
                File.Copy(_file, _backup, overwrite: true);
            }

            File.Move(_temp, _file, overwrite: true);
        }
    }

    private void Load()
    {
        AppState? state = null;
        var loadedFromBackup = false;
        foreach (var (path, isBackup) in new[] { (_file, false), (_backup, true) })
        {
            try
            {
                if (!File.Exists(path))
                {
                    continue;
                }

                state = JsonSerializer.Deserialize<AppState>(File.ReadAllText(path), JsonOptions);
                if (state is not null)
                {
                    loadedFromBackup = isBackup;
                    break;
                }
            }
            catch (Exception ex)
            {
                App.Log($"State load failed from {Path.GetFileName(path)}: {ex.GetType().Name}");
            }
        }

        if (state is null)
        {
            PreserveCorruptPrimary();

            State = new AppState();
        }
        else
        {
            State = state;
        }

        State.Favorites ??= [];
        State.Favorites.RemoveAll(string.IsNullOrWhiteSpace);
        State.History ??= [];
        State.History.RemoveAll(item => item is null || string.IsNullOrWhiteSpace(item.MediaId));
        State.Settings ??= new AppSettings();
        if (State.SchemaVersion < CurrentSchemaVersion)
        {
            State.SchemaVersion = CurrentSchemaVersion;
        }

        if (loadedFromBackup)
        {
            // Restore the primary from the valid backup on the next write.
            PreserveCorruptPrimary();
            Save();
        }
    }

    private void PreserveCorruptPrimary()
    {
        if (!File.Exists(_file))
        {
            return;
        }

        try
        {
            var preserved = _file + ".corrupt-" + DateTime.Now.ToString("yyyyMMdd-HHmmss");
            File.Copy(_file, preserved, overwrite: true);
            App.Log("Preserved corrupt state at " + preserved);
        }
        catch (Exception ex)
        {
            App.Log("Could not preserve corrupt state: " + ex.GetType().Name);
        }
    }
}
