using System.Globalization;
using System.Text.Json.Serialization;
using Microsoft.UI.Xaml.Media;

namespace CloudTv.Desktop.Models;

public sealed class HistoryEntry
{
    public required MediaItem Media { get; init; }
    public required HistoryRecord Record { get; init; }

    [JsonIgnore] public string TimeLabel => FormatTime(Record.WatchedAt);
    [JsonIgnore] public string MetaLine =>
        string.IsNullOrWhiteSpace(Record.ProviderName)
            ? $"{Media.KindLabel} · {Media.Year}"
            : $"{Media.KindLabel} · {Media.Year} · {Record.ProviderName} · {Record.SourceLabel}";
    [JsonIgnore] public string SubLine =>
        Record.Season > 0
            ? $"第 {Record.Season} 季 · 第 {Record.Episode} 集 · {Record.SizeText}".TrimEnd(' ', '·')
            : Record.SizeText;
    [JsonIgnore] public string ProgressLabel =>
        Record.DurationSeconds > 0 && Record.PositionSeconds > 0
            ? $"看到 {FormatClock(Record.PositionSeconds)} / {FormatClock(Record.DurationSeconds)}"
            : string.Empty;
    [JsonIgnore] public double ProgressFraction =>
        Record.DurationSeconds > 0 ? Math.Clamp(Record.PositionSeconds / Record.DurationSeconds, 0, 1) : 0;
    [JsonIgnore] public Microsoft.UI.Xaml.Visibility ProgressVisibility =>
        Record.DurationSeconds > 0 && Record.PositionSeconds > 0
            ? Microsoft.UI.Xaml.Visibility.Visible
            : Microsoft.UI.Xaml.Visibility.Collapsed;
    [JsonIgnore] public string ResumeLabel => Record.PositionSeconds >= 15 ? "继续观看" : "再次选源";
    [JsonIgnore] public ImageSource? Thumb => Media.PosterImage;

    private static string FormatTime(DateTimeOffset when)
    {
        var now = DateTimeOffset.Now;
        var local = when.ToLocalTime();
        if (now - when < TimeSpan.FromMinutes(1)) return "刚刚";
        if (now - when < TimeSpan.FromMinutes(60)) return $"{(int)(now - when).TotalMinutes} 分钟前";
        if (local.Date == now.Date) return "今天 " + local.ToString("HH:mm", CultureInfo.InvariantCulture);
        if (local.Date == now.Date.AddDays(-1)) return "昨天 " + local.ToString("HH:mm", CultureInfo.InvariantCulture);
        return local.ToString("yyyy/M/d", CultureInfo.InvariantCulture);
    }

    private static string FormatClock(double seconds)
    {
        var span = TimeSpan.FromSeconds(Math.Max(0, seconds));
        return span.TotalHours >= 1
            ? $"{(int)span.TotalHours}:{span.Minutes:00}:{span.Seconds:00}"
            : $"{span.Minutes}:{span.Seconds:00}";
    }
}
