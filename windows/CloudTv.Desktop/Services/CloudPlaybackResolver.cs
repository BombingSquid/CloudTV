using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>History only stores the ID of the transferred file. Resolve a fresh URL for each play.</summary>
public static class CloudPlaybackResolver
{
    private const string Prefix = "quark-";

    public static bool CanResume(HistoryRecord record) =>
        record.SourceId is { } id && id.StartsWith(Prefix, StringComparison.Ordinal) && id.Length > Prefix.Length;

    public static async Task<PlaybackStartRequest?> CreateResumeRequestAsync(
        MediaItem media, HistoryRecord record, CancellationToken token = default)
    {
        if (!CanResume(record))
        {
            return null;
        }

        var playback = await QuarkAccountService.ResolveSavedFileAsync(record.SourceId[Prefix.Length..], token);
        if (playback.Size <= 0)
        {
            playback = playback with { Size = record.CloudLength };
        }
        return BuildRequest(media, record.Season, record.Episode, playback);
    }

    public static PlaybackStartRequest BuildRequest(MediaItem media, int season, int episode, QuarkPlaybackSource playback)
    {
        if (playback.Size <= 0)
        {
            throw new InvalidOperationException("夸克未返回文件大小，无法进行分段播放。请重新选择片源。");
        }

        var source = new SourceCandidate
        {
            Id = Prefix + playback.FileId,
            ProviderId = "quark",
            ProviderName = "夸克网盘",
            ProviderGlyph = "夸",
            ProviderColor = "#0E9F8A",
            FileName = playback.FileName,
            Tags = ["网盘", "已转存"],
            SizeText = CloudShareFile.FormatSize(playback.Size),
            Audio = "音轨由播放器读取",
            Subtitle = "可加载字幕",
            Score = 0,
            Origin = "夸克网盘",
        };
        return new PlaybackStartRequest(media, source, season, episode, playback.Url, playback.Size);
    }
}
