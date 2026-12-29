namespace CloudTv.Desktop.Services;

internal static class QuarkHosts
{
    // A signed CDN URL does not grant the CDN access to the signed-in session.
    public static bool IsAccount(Uri uri) => OnSite(uri, "quark.cn");
    public static bool IsMedia(Uri uri) => IsAccount(uri) || OnSite(uri, "aliyuncs.com");
    public static bool IsLogin(Uri uri) => IsAccount(uri) || OnSite(uri, "uc.cn");

    private static bool OnSite(Uri uri, string domain) =>
        uri.IsAbsoluteUri && uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort &&
        uri.UserInfo.Length == 0 && (uri.IdnHost.Equals(domain, StringComparison.OrdinalIgnoreCase) ||
                                   uri.IdnHost.EndsWith("." + domain, StringComparison.OrdinalIgnoreCase));
}
