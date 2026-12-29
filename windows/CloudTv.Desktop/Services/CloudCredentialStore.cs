using System.Security.Cryptography;
using System.Text;

namespace CloudTv.Desktop.Services;

/// <summary>Only a DPAPI blob protected for this Windows user is written to disk.</summary>
public static class CloudCredentialStore
{
    private static readonly object Gate = new();
    private static string FilePath => Path.Combine(App.StorageRoot, "quark-session.dat");

    public static string? Get()
    {
        lock (Gate)
        {
            if (!File.Exists(FilePath))
            {
                return null;
            }

            try
            {
                var plain = Dpapi.Unprotect(File.ReadAllBytes(FilePath));
                try
                {
                    var value = Encoding.UTF8.GetString(plain);
                    return IsValid(value) ? value : null;
                }
                finally
                {
                    CryptographicOperations.ZeroMemory(plain);
                }
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or System.ComponentModel.Win32Exception)
            {
                App.Log("Unable to read sign-in data: " + ex.GetType().Name);
                return null;
            }
        }
    }

    private static bool IsValid(string value) =>
        !string.IsNullOrWhiteSpace(value) && !value.Any(char.IsControl);

    public static void Save(string cookie)
    {
        if (!IsValid(cookie))
        {
            throw new ArgumentException("登录会话无效。", nameof(cookie));
        }

        lock (Gate)
        {
            var plain = Encoding.UTF8.GetBytes(cookie);
            var temporary = FilePath + ".tmp";
            try
            {
                File.WriteAllBytes(temporary, Dpapi.Protect(plain));
                File.Move(temporary, FilePath, overwrite: true);
            }
            finally
            {
                CryptographicOperations.ZeroMemory(plain);
                File.Delete(temporary);
            }
        }
    }

    public static void Clear()
    {
        lock (Gate)
        {
            File.Delete(FilePath);
            File.Delete(FilePath + ".tmp");
        }
    }
}
