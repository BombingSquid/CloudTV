using System.Text;
using System.Text.Json;

namespace CloudTv.Desktop.Services;

public sealed class CloudSession
{
    public string Cookie { get; set; } = string.Empty;
    public string SavedAt { get; set; } = string.Empty;
}

/// <summary>
/// Local store for cloud-drive session cookies captured from the in-app
/// WebView2 login window. Cookies are DPAPI-protected (CurrentUser, app-bound
/// entropy) in cloud-session.json. The previous plaintext dictionary format
/// is migrated on first load. Decryption or parsing failures degrade to
/// "not logged in" rather than crashing playback.
/// </summary>
public static class CloudCredentialStore
{
    private static readonly object Gate = new();
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web)
    {
        WriteIndented = true,
    };

    private static string FilePath => Path.Combine(App.StorageRoot, "cloud-session.json");

    private sealed class StoredFile
    {
        public int Version { get; set; } = 2;
        public Dictionary<string, StoredSession> Sessions { get; set; } =
            new(StringComparer.OrdinalIgnoreCase);
    }

    private sealed class StoredSession
    {
        public string ProtectedCookie { get; set; } = string.Empty;
        public string SavedAt { get; set; } = string.Empty;
    }

    public static CloudSession? Get(string provider)
    {
        lock (Gate)
        {
            try
            {
                var file = LoadStored();
                return file is not null && file.Sessions.TryGetValue(provider, out var stored)
                    ? Decrypt(stored)
                    : null;
            }
            catch (Exception ex)
            {
                App.Log($"Cloud session read failed for {provider}: {ex.Message}");
                return null;
            }
        }
    }

    public static void Save(string provider, string cookie)
    {
        if (string.IsNullOrWhiteSpace(cookie))
        {
            throw new ArgumentException("登录会话为空。", nameof(cookie));
        }

        lock (Gate)
        {
            var file = LoadStored() ?? new StoredFile();
            var protectedCookie = Dpapi.Protect(Encoding.UTF8.GetBytes(cookie));
            file.Sessions[provider] = new StoredSession
            {
                ProtectedCookie = Convert.ToBase64String(protectedCookie),
                SavedAt = DateTimeOffset.Now.ToString("O"),
            };
            Persist(file);
        }

        App.Log($"Cloud session saved for {provider} ({cookie.Length} chars)");
    }

    public static void Clear(string provider)
    {
        lock (Gate)
        {
            var file = LoadStored();
            if (file is not null && file.Sessions.Remove(provider))
            {
                Persist(file);
                App.Log($"Cloud session cleared for {provider}");
            }
        }
    }

    private static CloudSession? Decrypt(StoredSession stored)
    {
        if (string.IsNullOrWhiteSpace(stored.ProtectedCookie))
        {
            return null;
        }

        try
        {
            var protectedBytes = Convert.FromBase64String(stored.ProtectedCookie);
            var plain = Dpapi.Unprotect(protectedBytes);
            var cookie = Encoding.UTF8.GetString(plain);
            return string.IsNullOrWhiteSpace(cookie)
                ? null
                : new CloudSession { Cookie = cookie, SavedAt = stored.SavedAt };
        }
        catch (Exception ex)
        {
            App.Log("Cloud session decrypt failed: " + ex.Message);
            return null;
        }
    }

    /// <summary>Returns null only when the file cannot be understood at all.</summary>
    private static StoredFile? LoadStored()
    {
        if (!File.Exists(FilePath))
        {
            return new StoredFile();
        }

        string text;
        try
        {
            text = File.ReadAllText(FilePath);
        }
        catch (Exception ex)
        {
            App.Log("Cloud session load failed: " + ex.Message);
            return null;
        }

        if (string.IsNullOrWhiteSpace(text))
        {
            return new StoredFile();
        }

        try
        {
            using var document = JsonDocument.Parse(text);
            if (document.RootElement.ValueKind != JsonValueKind.Object)
            {
                return null;
            }

            if (document.RootElement.TryGetProperty("sessions", out _))
            {
                var loaded = JsonSerializer.Deserialize<StoredFile>(text, JsonOptions) ?? new StoredFile();
                loaded.Sessions = new Dictionary<string, StoredSession>(
                    loaded.Sessions ?? new Dictionary<string, StoredSession>(),
                    StringComparer.OrdinalIgnoreCase);
                return loaded;
            }

            // Pre-DPAPI format: { "quark": { "Cookie": "...", "SavedAt": "..." }, ... }
            var legacy = JsonSerializer.Deserialize<Dictionary<string, CloudSession>>(text);
            var migrated = new StoredFile();
            if (legacy is not null)
            {
                foreach (var (provider, session) in legacy)
                {
                    if (string.IsNullOrWhiteSpace(session.Cookie))
                    {
                        continue;
                    }

                    migrated.Sessions[provider] = new StoredSession
                    {
                        ProtectedCookie = Convert.ToBase64String(Dpapi.Protect(Encoding.UTF8.GetBytes(session.Cookie))),
                        SavedAt = session.SavedAt,
                    };
                }
            }

            Persist(migrated);
            App.Log("Cloud sessions migrated to DPAPI format.");
            return migrated;
        }
        catch (Exception ex)
        {
            App.Log("Cloud session load failed: " + ex.Message);
            return null;
        }
    }

    private static void Persist(StoredFile file)
    {
        Directory.CreateDirectory(App.StorageRoot);
        var temp = FilePath + ".tmp";
        File.WriteAllText(temp, JsonSerializer.Serialize(file, JsonOptions), new UTF8Encoding(false));
        File.Move(temp, FilePath, overwrite: true);
    }
}
