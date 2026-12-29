namespace CloudTv.Desktop.Services;

internal static class MpvRuntime
{
    public static string Executable()
    {
        var path = Path.Combine(AppContext.BaseDirectory, "Assets", "mpv", "mpv.exe");
        return File.Exists(path) ? path : throw new FileNotFoundException("缺少 mpv 播放组件，请重新安装 CloudTV。");
    }
}
