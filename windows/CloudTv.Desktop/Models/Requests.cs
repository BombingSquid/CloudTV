namespace CloudTv.Desktop.Models;

public sealed record SearchRequest(
    string? Query = null,
    string? Kind = null,
    string? Genre = null,
    int? Year = null,
    string? Sort = null);

public sealed record PlaybackStartRequest(
    MediaItem Media,
    SourceCandidate Source,
    int Season = 0,
    int Episode = 0,
    string? CloudUrl = null,
    long CloudLength = 0);
