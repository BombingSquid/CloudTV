namespace CloudTv.Desktop.Models;

public sealed class OnlineSubtitle
{
    public required string Id { get; init; }
    public required string Url { get; init; }
    public string Language { get; init; } = string.Empty;
    public string FileName { get; init; } = string.Empty;
    public string ReleaseName { get; init; } = string.Empty;
    public string Encoding { get; init; } = string.Empty;
    public double Fps { get; init; }

    public string LanguageLabel => Language.ToLowerInvariant() switch
    {
        "zho" or "chi" or "zh" or "zh-cn" or "zh-tw" or "chs" or "cht" => "中文",
        "eng" or "en" => "English",
        "jpn" or "ja" => "日本語",
        "kor" or "ko" => "한국어",
        "spa" or "es" => "Español",
        "fra" or "fre" or "fr" => "Français",
        "deu" or "ger" or "de" => "Deutsch",
        _ => Language,
    };

    public string DisplayText
    {
        get
        {
            var name = !string.IsNullOrWhiteSpace(FileName) ? FileName : ReleaseName;
            if (string.IsNullOrWhiteSpace(name))
            {
                name = "字幕 " + Id;
            }

            var fps = Fps > 0 ? $" · {Fps:0.###}fps" : string.Empty;
            return $"{LanguageLabel} · {name}{fps}";
        }
    }
}
