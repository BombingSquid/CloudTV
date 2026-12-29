namespace CloudTv.Desktop.Models;

public sealed class AppSettings
{
    public bool HardwareDecoding { get; set; } = true;
    public bool AutoAlignSubtitles { get; set; } = true;
    public bool AutoPlay { get; set; } = true;
    public bool EnableTorrentio { get; set; } = true;
    public bool EnableKnaben { get; set; } = true;
    public bool SearchQuarkShares { get; set; } = true;
    public double PlaybackSpeed { get; set; } = 1;
    public double PlaybackVolume { get; set; } = 80;
    public bool PreferCloudSources { get; set; }
}

public sealed class HistoryRecord
{
    public string MediaId { get; set; } = string.Empty;
    public string SourceId { get; set; } = string.Empty;
    public string SourceLabel { get; set; } = string.Empty;
    public string ProviderName { get; set; } = string.Empty;
    public string SizeText { get; set; } = string.Empty;
    public long CloudLength { get; set; }
    public int Season { get; set; }
    public int Episode { get; set; }
    public double PositionSeconds { get; set; }
    public double DurationSeconds { get; set; }
    public DateTimeOffset WatchedAt { get; set; }
}

public sealed class AppState
{
    public int SchemaVersion { get; set; } = 1;
    public List<string> Favorites { get; set; } = [];
    public List<HistoryRecord> History { get; set; } = [];
    public AppSettings Settings { get; set; } = new();
}
