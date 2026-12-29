using System.Text.RegularExpressions;

namespace CloudTv.Desktop.Models;

/// <summary>A real file inside a public cloud-drive share, resolved anonymously.</summary>
public sealed class CloudShareFile
{
    public required string Name { get; init; }
    public string Path { get; init; } = string.Empty;
    public long Size { get; init; }
    public string Fid { get; init; } = string.Empty;
    public string ParentId { get; init; } = string.Empty;
    public CloudShare? Share { get; init; }

    public static CloudShareFile? SelectForPlayback(IReadOnlyList<CloudShareFile> files, int season, int episode)
    {
        var largestFirst = files.OrderByDescending(file => file.Size);
        if (episode <= 0)
        {
            return largestFirst.FirstOrDefault();
        }

        var exact = new Regex($@"S0*{season}[ ._-]*E0*{episode}(?!\d)", RegexOptions.IgnoreCase);
        var match = largestFirst.FirstOrDefault(file => exact.IsMatch(file.Name));
        if (match is not null)
        {
            return match;
        }

        // An unlabelled season is ambiguous when multiple folders contain the same episode.
        var chinese = new Regex($@"第\s*0*{episode}\s*集");
        var namedSeason = new Regex(@"(?:第\s*0*(\d+)\s*季|(?:Season\s*|S)0*(\d+)(?!\d))", RegexOptions.IgnoreCase);
        var candidates = new List<CloudShareFile>();
        foreach (var file in largestFirst.Where(file => chinese.IsMatch(file.Name)))
        {
            var label = namedSeason.Match(file.Path + "/" + file.Name);
            if (!label.Success)
            {
                candidates.Add(file);
            }
            else if (int.TryParse(label.Groups[1].Value + label.Groups[2].Value, out var actual) && actual == season)
            {
                return file;
            }
        }

        return season == 1 && candidates.Count == 1 ? candidates[0] : null;
    }

    public string SizeText => FormatSize(Size);

    public static string FormatSize(long size)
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

        return unit == 0 ? $"{value:0} {units[unit]}" : $"{value:0.#} {units[unit]}";
    }

    public string Kind
    {
        get
        {
            var extension = System.IO.Path.GetExtension(Name).TrimStart('.').ToUpperInvariant();
            return extension.Length == 0 ? "FILE" : extension;
        }
    }

    public string MetaLine => string.IsNullOrWhiteSpace(Path)
        ? SizeText
        : $"{Path.TrimEnd('/')} · {SizeText}";
}
