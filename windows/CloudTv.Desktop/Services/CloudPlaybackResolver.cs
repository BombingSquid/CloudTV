using CloudTv.Desktop.Models;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Rebuilds a cloud playback from its history row. New rows carry the share
/// and file identity (CloudPlaybackReference) so no PanSou search is needed.
/// Older rows only have SourceId ("quark-&lt;fid&gt;" / "baidu-&lt;fs_id&gt;") and are
/// resolved from the already-transferred file in TVCloud / CloudTV.
/// </summary>
public static class CloudPlaybackResolver
{
    public static CloudPlaybackReference FromShareFile(CloudShare share, CloudShareFile file) => new()
    {
        Provider = file.Provider,
        ShareUrl = share.Url,
        SharePassword = share.Password,
        ShareNote = share.Note,
        ShareSource = share.Source,
        FileName = file.Name,
        FilePath = file.Path,
        Size = file.Size,
        Fid = file.Fid,
        FidToken = file.FidToken,
        ParentId = file.ParentId,
    };

    private static CloudShare ToShare(CloudPlaybackReference cloud) => new()
    {
        Provider = cloud.Provider,
        Url = cloud.ShareUrl,
        Password = cloud.SharePassword,
        Note = cloud.ShareNote,
        Source = cloud.ShareSource,
    };

    private static CloudShareFile ToFile(CloudPlaybackReference cloud, CloudShare share) => new()
    {
        Provider = cloud.Provider,
        Name = cloud.FileName,
        Path = cloud.FilePath,
        Size = cloud.Size,
        Fid = cloud.Fid,
        FidToken = cloud.FidToken,
        ParentId = cloud.ParentId,
        Share = share,
    };

    public static bool CanResume(HistoryRecord record) =>
        record.Cloud is { IsUsable: true } || TryParseLegacy(record.SourceId, out _, out _);

    public static async Task<PlaybackStartRequest?> CreateResumeRequestAsync(
        MediaItem media,
        HistoryRecord record,
        CancellationToken token = default)
    {
        if (record.Cloud is { IsUsable: true } cloud)
        {
            return await FromReferenceAsync(media, record, cloud, token);
        }

        if (TryParseLegacy(record.SourceId, out var provider, out var fileId))
        {
            return await FromLegacyAsync(media, record, provider, fileId, token);
        }

        return null;
    }

    private static async Task<PlaybackStartRequest> FromReferenceAsync(
        MediaItem media,
        HistoryRecord record,
        CloudPlaybackReference cloud,
        CancellationToken token)
    {
        var share = ToShare(cloud);
        var file = ToFile(cloud, share);
        string url;
        string fileName;
        string fileId;
        string? headerFields = null;
        long length;
        if (cloud.Provider == "quark")
        {
            var playback = await QuarkAccountService.PreparePlaybackAsync(share, file, token);
            url = playback.Url;
            fileName = playback.FileName;
            fileId = playback.FileId;
            headerFields = playback.HeaderFields;
            length = playback.Size > 0 ? playback.Size : cloud.Size;
        }
        else if (cloud.Provider == "baidu")
        {
            var playback = await BaiduAccountService.PreparePlaybackAsync(share, file, token);
            url = playback.Url;
            fileName = playback.FileName;
            fileId = playback.FileId;
            length = playback.Size > 0 ? playback.Size : cloud.Size;
        }
        else
        {
            throw new InvalidOperationException("这条历史记录的网盘类型暂不支持续播。");
        }

        return BuildRequest(media, record, cloud.Provider, url, fileName, fileId, headerFields, length, cloud);
    }

    private static async Task<PlaybackStartRequest> FromLegacyAsync(
        MediaItem media,
        HistoryRecord record,
        string provider,
        string fileId,
        CancellationToken token)
    {
        string url;
        string fileName;
        string? headerFields = null;
        long length;
        if (provider == "quark")
        {
            var playback = await QuarkAccountService.ResolveSavedFileAsync(fileId, token);
            url = playback.Url;
            fileName = playback.FileName;
            headerFields = playback.HeaderFields;
            length = playback.Size;
        }
        else
        {
            var playback = await BaiduAccountService.ResolveSavedFileAsync(fileId, token);
            url = playback.Url;
            fileName = playback.FileName;
            length = playback.Size;
        }

        return BuildRequest(media, record, provider, url, fileName, fileId, headerFields, length, null);
    }

    private static PlaybackStartRequest BuildRequest(
        MediaItem media,
        HistoryRecord record,
        string provider,
        string url,
        string fileName,
        string fileId,
        string? headerFields,
        long length,
        CloudPlaybackReference? cloud)
    {
        var providerName = string.IsNullOrWhiteSpace(record.ProviderName)
            ? provider == "baidu" ? "百度网盘" : "夸克网盘"
            : record.ProviderName;
        var sizeText = string.IsNullOrWhiteSpace(record.SizeText)
            ? FormatSizeText(length)
            : record.SizeText;
        var source = new SourceCandidate
        {
            Id = provider + "-" + fileId,
            ProviderId = provider,
            ProviderName = providerName,
            ProviderGlyph = provider == "baidu" ? "百" : "夸",
            ProviderColor = provider == "baidu" ? "#2932E1" : "#0E9F8A",
            FileName = fileName,
            Tags = ["网盘", "已转存"],
            SizeText = sizeText,
            Audio = "音轨由播放器读取",
            Subtitle = "可加载字幕",
            Score = 0,
            Origin = providerName,
        };
        return new PlaybackStartRequest(
            media,
            source,
            record.Season,
            record.Episode,
            url,
            fileName,
            headerFields,
            DirectLength: length)
        {
            Cloud = cloud,
        };
    }

    private static bool TryParseLegacy(string sourceId, out string provider, out string fileId)
    {
        provider = string.Empty;
        fileId = string.Empty;
        var dash = sourceId.IndexOf('-');
        if (dash <= 0 || dash == sourceId.Length - 1)
        {
            return false;
        }

        provider = sourceId[..dash].ToLowerInvariant();
        if (provider is not ("quark" or "baidu"))
        {
            return false;
        }

        fileId = sourceId[(dash + 1)..];
        return true;
    }

    private static string FormatSizeText(long size)
    {
        if (size <= 0)
        {
            return "大小未知";
        }

        string[] units = ["B", "KB", "MB", "GB", "TB"];
        double value = size;
        var unit = 0;
        while (value >= 1024 && unit < units.Length - 1)
        {
            value /= 1024;
            unit++;
        }

        return unit == 0
            ? $"{value:0} {units[unit]}"
            : $"{value:0.#} {units[unit]}";
    }
}
