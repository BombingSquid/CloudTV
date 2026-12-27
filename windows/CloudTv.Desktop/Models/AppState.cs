namespace CloudTv.Desktop.Models;

public sealed class AppSettings
{
    public bool HardwareDecoding { get; set; } = true;
    public bool AutoAlignSubtitles { get; set; } = true;
    public bool AutoPlay { get; set; } = true;
    public bool EnableTorrentio { get; set; } = true;
    public bool EnableKnaben { get; set; } = true;
    public bool SearchQuarkShares { get; set; } = true;
    public bool SearchBaiduShares { get; set; } = true;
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
    public int Season { get; set; }
    public int Episode { get; set; }
    public double PositionSeconds { get; set; }
    public double DurationSeconds { get; set; }
    public DateTimeOffset WatchedAt { get; set; }
    /// <summary>
    /// For a cloud-share playback: enough of the share/file identity to resolve
    /// it again without another PanSou search. Null for torrent/magnet plays.
    /// </summary>
    public CloudPlaybackReference? Cloud { get; set; }
}

/// <summary>The share file behind a cloud playback, persisted in the history row.</summary>
public sealed class CloudPlaybackReference
{
    public string Provider { get; set; } = string.Empty;
    public string ShareUrl { get; set; } = string.Empty;
    public string SharePassword { get; set; } = string.Empty;
    public string ShareNote { get; set; } = string.Empty;
    public string ShareSource { get; set; } = string.Empty;
    public string FileName { get; set; } = string.Empty;
    public string FilePath { get; set; } = string.Empty;
    public long Size { get; set; }
    public string Fid { get; set; } = string.Empty;
    public string FidToken { get; set; } = string.Empty;
    public string ParentId { get; set; } = string.Empty;

    public bool IsUsable =>
        Provider is "quark" or "baidu" &&
        !string.IsNullOrWhiteSpace(ShareUrl) &&
        !string.IsNullOrWhiteSpace(FileName) &&
        !string.IsNullOrWhiteSpace(Fid);
}

public sealed class AppState
{
    public int SchemaVersion { get; set; } = 1;
    public List<string> Favorites { get; set; } = [];
    public List<HistoryRecord> History { get; set; } = [];
    public AppSettings Settings { get; set; } = new();
}
