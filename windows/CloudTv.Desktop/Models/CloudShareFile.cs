namespace CloudTv.Desktop.Models;

/// <summary>A real file inside a public cloud-drive share, resolved anonymously.</summary>
public sealed class CloudShareFile
{
    public required string Name { get; init; }
    public required string Provider { get; init; }
    public string Path { get; init; } = string.Empty;
    public long Size { get; init; }
    public string Fid { get; init; } = string.Empty;
    public string FidToken { get; init; } = string.Empty;
    public string ParentId { get; init; } = string.Empty;
    public CloudShare? Share { get; init; }

    public string SizeText
    {
        get
        {
            if (Size <= 0)
            {
                return "大小未知";
            }

            string[] units = ["B", "KB", "MB", "GB", "TB"];
            double value = Size;
            var unit = 0;
            while (value >= 1024 && unit < units.Length - 1)
            {
                value /= 1024;
                unit++;
            }

            return unit == 0 ? $"{value:0} {units[unit]}" : $"{value:0.#} {units[unit]}";
        }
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
