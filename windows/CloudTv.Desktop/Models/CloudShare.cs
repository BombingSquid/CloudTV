using System.Text.Json;
using System.Text.RegularExpressions;

namespace CloudTv.Desktop.Models;

public sealed class CloudShare
{
    private CloudShare(string id, string password, string note, string source)
    {
        Id = id;
        Password = password;
        Note = note;
        Source = source;
    }

    public string Id { get; }
    public string Url => "https://pan.quark.cn/s/" + Id;
    public string Password { get; }
    public string Note { get; }
    public string Source { get; }
    public string ProviderName => "夸克网盘";
    public string DisplayNote => string.IsNullOrWhiteSpace(Note) ? "(无标题)" : Note.Trim();
    public string MetaLine => ProviderName + (Password.Length == 0 ? "" : " · 有提取码") +
                              (Source.Length == 0 ? "" : " · " + Source);

    public static CloudShare? Parse(string text, string password = "", string note = "", string source = "")
    {
        var match = Regex.Match(text, @"https?://[^\s，。；）]+", RegexOptions.IgnoreCase);
        if (!match.Success ||
            !Uri.TryCreate(match.Value.TrimEnd(')', ',', ';'), UriKind.Absolute, out var uri) ||
            uri.Scheme != Uri.UriSchemeHttps || !uri.IsDefaultPort || uri.UserInfo.Length != 0 ||
            uri.IdnHost != "pan.quark.cn")
        {
            return null;
        }

        var path = Regex.Match(uri.AbsolutePath, @"^/s/([a-zA-Z0-9_-]{1,128})/?$");
        if (!path.Success)
        {
            return null;
        }

        if (string.IsNullOrWhiteSpace(password))
        {
            var query = Regex.Match(uri.Query, @"[?&](?:pwd|passcode)=([^&]*)", RegexOptions.IgnoreCase);
            password = query.Success ? Uri.UnescapeDataString(query.Groups[1].Value) : string.Empty;
        }

        if (string.IsNullOrWhiteSpace(password))
        {
            password = Regex.Match(text, @"(?:提取码|密码|访问码)\s*[:：=]?\s*([a-zA-Z0-9]{4})(?![a-zA-Z0-9])").Groups[1].Value;
        }

        return new CloudShare(path.Groups[1].Value, password.Trim(), note.Trim(), source.Trim());
    }

    public static IReadOnlyList<CloudShare> ParseSearchResults(string json)
    {
        using var document = JsonDocument.Parse(json);
        if (document.RootElement.ValueKind != JsonValueKind.Object ||
            !document.RootElement.TryGetProperty("merged_by_type", out var merged) ||
            merged.ValueKind != JsonValueKind.Object || !merged.TryGetProperty("quark", out var entries) ||
            entries.ValueKind != JsonValueKind.Array)
        {
            return [];
        }

        var found = new List<CloudShare>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var entry in entries.EnumerateArray())
        {
            if (entry.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            string Field(string key) =>
                entry.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.String
                    ? value.GetString() ?? string.Empty : string.Empty;
            var share = Parse(Field("url"), Field("password"), Field("note"), Field("source"));
            if (share is not null && seen.Add(share.Id))
            {
                found.Add(share);
                if (found.Count == 5)
                {
                    break;
                }
            }
        }

        return found;
    }
}
