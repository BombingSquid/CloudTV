using Microsoft.UI.Xaml.Media;
using Windows.UI;

namespace CloudTv.Desktop.Models;

/// <summary>A public cloud-drive share link found by the bundled PanSou sidecar.</summary>
public sealed class CloudShare
{
    public required string Provider { get; init; }
    public required string Url { get; init; }
    public string Password { get; init; } = string.Empty;
    public string Note { get; init; } = string.Empty;
    public string Source { get; init; } = string.Empty;

    public string ProviderName => Provider switch
    {
        "aliyun" => "阿里云盘",
        "quark" => "夸克网盘",
        "baidu" => "百度网盘",
        _ => Provider,
    };

    public string ProviderGlyph => Provider switch
    {
        "aliyun" => "阿",
        "quark" => "夸",
        "baidu" => "百",
        _ => "云",
    };

    public string ProviderColor => Provider switch
    {
        "aliyun" => "#2F62FF",
        "quark" => "#0E9F8A",
        "baidu" => "#2932E1",
        _ => "#47617F",
    };

    public string DisplayNote => string.IsNullOrWhiteSpace(Note) ? "(无标题)" : Note.Trim();

    public string MetaLine
    {
        get
        {
            var password = string.IsNullOrWhiteSpace(Password) ? "无提取码" : $"提取码 {Password}";
            return string.IsNullOrWhiteSpace(Source)
                ? $"{ProviderName} · {password}"
                : $"{ProviderName} · {password} · {Source}";
        }
    }

    public Brush ProviderBrush
    {
        get
        {
            var hex = ProviderColor.TrimStart('#');
            return new SolidColorBrush(Color.FromArgb(
                255,
                Convert.ToByte(hex[..2], 16),
                Convert.ToByte(hex.Substring(2, 2), 16),
                Convert.ToByte(hex.Substring(4, 2), 16)));
        }
    }
}
