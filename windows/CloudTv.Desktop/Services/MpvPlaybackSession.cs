using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace CloudTv.Desktop.Services;

public sealed record MpvTrack(
    int Id,
    string Type,
    string? Title,
    string? Language,
    string? Codec,
    bool Selected,
    bool IsExternal);

/// <summary>
/// One embedded mpv process. A Win32 child window is positioned over the XAML
/// video surface and passed to mpv via --wid. The mpv IPC pipe powers the
/// play/pause, seek and time display controls in PlayerPage.
/// </summary>
public sealed class MpvPlaybackSession : IAsyncDisposable
{
    private const uint WsChild = 0x40000000;
    private const uint WsVisible = 0x10000000;
    private const uint WsClipChildren = 0x02000000;
    private const uint WsClipSiblings = 0x04000000;
    private const uint SsBlackRect = 0x00000004;
    private const uint WsExNoActivate = 0x08000000;
    private const uint SwpNoActivate = 0x0010;
    private const uint SwpFrameChanged = 0x0020;
    private const uint SwpShowWindow = 0x0040;

    private Process? _process;
    private MpvIpcClient? _ipc;
    private IntPtr _hwnd;
    private int _disposed;

    public string LogFile { get; }
    public string Url { get; }
    public double Position { get; private set; }
    public double Duration { get; private set; }
    public bool IsPaused { get; private set; }
    public bool Ended { get; private set; }
    public bool HasExited => _process is null || _process.HasExited;

    private MpvPlaybackSession(Process process, MpvIpcClient ipc, IntPtr hwnd, string logFile, string url)
    {
        _process = process;
        _ipc = ipc;
        _hwnd = hwnd;
        LogFile = logFile;
        Url = url;
    }

    public static async Task<MpvPlaybackSession> StartAsync(
        IntPtr parentHwnd,
        int x,
        int y,
        int width,
        int height,
        string url,
        string storageRoot,
        bool hardwareDecoding,
        CancellationToken token,
        string? httpHeaderFields = null,
        bool insecureTls = false)
    {
        var mpvExe = await MpvRuntime.EnsureAsync(storageRoot, token);
        var logs = Path.Combine(storageRoot, "logs");
        Directory.CreateDirectory(logs);
        var logFile = Path.Combine(logs, $"mpv-{DateTime.Now:yyyyMMdd-HHmmss}-{Environment.ProcessId}.log");
        var pipeName = "cloudtv-mpv-" + Guid.NewGuid().ToString("N");
        var hwnd = CreateChildWindow(parentHwnd, x, y, width, height);
        Process? process = null;
        MpvIpcClient? ipc = null;
        try
        {
            var startInfo = new ProcessStartInfo
            {
                FileName = mpvExe,
                UseShellExecute = false,
                CreateNoWindow = true,
                WorkingDirectory = Path.GetDirectoryName(mpvExe)!,
            };
            // The embedded child HWND is render-only: it is disabled and never
            // activated (see CreateChildWindow), and mpv's own OSC, cursor
            // handling and key bindings are off. XAML owns every control and
            // keyboard shortcut, so pressing Space/F11/Esc after clicking the
            // video cannot silently move focus into mpv and bypass the page.
            foreach (var argument in new[]
                     {
                         "--no-config",
                         "--idle=no",
                         "--force-window=yes",
                         "--keep-open=yes",
                         "--osc=no",
                         "--osd-level=1",
                         "--input-default-bindings=no",
                         "--input-vo-keyboard=no",
                         "--input-cursor=no",
                         hardwareDecoding ? "--hwdec=auto-safe" : "--hwdec=no",
                         "--demuxer-max-bytes=64MiB",
                         "--demuxer-readahead-secs=30",
                         // Avoid a seek to the last cluster just to refine the duration;
                         // on a torrent stream that is another whole piece to download.
                         "--demuxer-mkv-probe-video-duration=no",
                         "--volume=80",
                         "--wid=" + hwnd.ToInt64().ToString(CultureInfo.InvariantCulture),
                         @"--input-ipc-server=\\.\pipe\" + pipeName,
                         "--log-file=" + logFile,
                         "--msg-level=all=info",
                         url,
                     })
            {
                startInfo.ArgumentList.Add(argument);
            }

            if (!string.IsNullOrWhiteSpace(httpHeaderFields))
            {
                startInfo.ArgumentList.Add("--http-header-fields=" + httpHeaderFields);
            }

            if (insecureTls)
            {
                startInfo.ArgumentList.Add("--tls-verify=no");
            }

            process = new Process { StartInfo = startInfo };
            if (!process.Start())
            {
                throw new InvalidOperationException("mpv 进程没有启动。");
            }

            ChildProcessJob.Attach(process);
            ipc = await MpvIpcClient.ConnectAsync(pipeName, TimeSpan.FromSeconds(12), token);
            var session = new MpvPlaybackSession(process, ipc, hwnd, logFile, url);
            return session;
        }
        catch (Exception ex)
        {
            try { process?.Kill(entireProcessTree: true); } catch { }
            try { if (ipc is not null) await ipc.DisposeAsync(); } catch { }
            try { if (hwnd != IntPtr.Zero) DestroyWindow(hwnd); } catch { }
            var tail = ReadLogTail(logFile);
            throw new InvalidOperationException("无法启动 mpv 播放器。" + (tail.Length > 0 ? " mpv 日志：" + tail : string.Empty), ex);
        }
    }

    public async Task RefreshAsync(CancellationToken token = default)
    {
        if (_ipc is null)
        {
            return;
        }

        try
        {
            var position = await GetNumberAsync("time-pos", token);
            if (position is not null) Position = position.Value;
            var duration = await GetNumberAsync("duration", token);
            if (duration is not null) Duration = duration.Value;
            var pause = await GetBoolAsync("pause", token);
            if (pause is not null) IsPaused = pause.Value;
            var ended = await GetBoolAsync("eof-reached", token);
            if (ended is not null) Ended = ended.Value;
        }
        catch (Exception ex) when (ex is IOException or TimeoutException or OperationCanceledException or ObjectDisposedException)
        {
            // mpv may have exited (end of file or user quit). The UI checks HasExited.
        }
    }

    private async Task<double?> GetNumberAsync(string name, CancellationToken token)
    {
        var data = await _ipc!.GetPropertyAsync(name, token);
        if (data is { ValueKind: JsonValueKind.Number } value)
        {
            return value.GetDouble();
        }

        return null;
    }

    private async Task<bool?> GetBoolAsync(string name, CancellationToken token)
    {
        var data = await _ipc!.GetPropertyAsync(name, token);
        return data?.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            _ => null,
        };
    }

    public async Task TogglePauseAsync()
    {
        if (_ipc is null)
        {
            return;
        }

        if (Ended)
        {
            await SeekAsync(0);
            IsPaused = false;
            await _ipc.CommandAsync("set_property", "pause", false);
            Ended = false;
            return;
        }

        IsPaused = !IsPaused;
        await _ipc.CommandAsync("set_property", "pause", IsPaused);
    }

    public async Task SetPausedAsync(bool paused)
    {
        if (_ipc is null)
        {
            return;
        }

        IsPaused = paused;
        await _ipc.CommandAsync("set_property", "pause", paused);
    }

    public async Task SeekAsync(double seconds)
    {
        if (_ipc is null)
        {
            return;
        }

        var maximum = Duration > 0 ? Duration : double.MaxValue;
        var clamped = Math.Clamp(seconds, 0, maximum);
        await _ipc.CommandAsync("seek", clamped, "absolute+exact");
        Position = clamped;
        Ended = false;
    }

    public async Task<IReadOnlyList<MpvTrack>> GetTracksAsync(CancellationToken token = default)
    {
        if (_ipc is null)
        {
            return [];
        }

        var data = await _ipc.GetPropertyAsync("track-list", token);
        if (data is not { ValueKind: JsonValueKind.Array } list)
        {
            return [];
        }

        var tracks = new List<MpvTrack>();
        foreach (var entry in list.EnumerateArray())
        {
            if (entry.ValueKind != JsonValueKind.Object)
            {
                continue;
            }

            var id = entry.TryGetProperty("id", out var idElement) && idElement.TryGetInt32(out var value) ? value : 0;
            var type = entry.TryGetProperty("type", out var typeElement) && typeElement.ValueKind == JsonValueKind.String
                ? typeElement.GetString() ?? "unknown"
                : "unknown";
            var title = entry.TryGetProperty("title", out var titleElement) && titleElement.ValueKind == JsonValueKind.String
                ? titleElement.GetString()
                : null;
            var language = entry.TryGetProperty("lang", out var langElement) && langElement.ValueKind == JsonValueKind.String
                ? langElement.GetString()
                : null;
            var codec = entry.TryGetProperty("codec", out var codecElement) && codecElement.ValueKind == JsonValueKind.String
                ? codecElement.GetString()
                : null;
            var selected = entry.TryGetProperty("selected", out var selectedElement) &&
                           selectedElement.ValueKind == JsonValueKind.True;
            var external = entry.TryGetProperty("external", out var externalElement) &&
                           externalElement.ValueKind == JsonValueKind.True;
            tracks.Add(new MpvTrack(id, type, title, language, codec, selected, external));
        }

        return tracks;
    }

    public async Task<bool> SelectTrackAsync(string type, int? id)
    {
        if (_ipc is null)
        {
            return false;
        }

        var property = type == "audio" ? "aid" : "sid";
        object value = id is int trackId ? trackId : "no";
        return await _ipc.CommandAsync("set_property", property, value);
    }

    public async Task<double> GetSubtitleDelayAsync(CancellationToken token = default) =>
        await GetNumberAsync("sub-delay", token) ?? 0;

    public async Task<bool> SetSubtitleDelayAsync(double seconds) =>
        _ipc is not null && await _ipc.CommandAsync("set_property", "sub-delay", Math.Round(seconds, 3));

    public async Task<double> GetSpeedAsync(CancellationToken token = default) =>
        await GetNumberAsync("speed", token) ?? 1;

    public async Task<bool> SetSpeedAsync(double speed) =>
        _ipc is not null && await _ipc.CommandAsync("set_property", "speed", Math.Round(speed, 2));

    public async Task<double> GetVideoFpsAsync(CancellationToken token = default)
    {
        if (_ipc is null)
        {
            return 0;
        }

        try
        {
            var fps = await GetNumberAsync("container-fps", token) ?? 0;
            if (fps <= 0)
            {
                fps = await GetNumberAsync("estimated-vf-fps", token) ?? 0;
            }

            return fps > 0 ? fps : 0;
        }
        catch
        {
            return 0;
        }
    }

    public async Task<double> GetSubtitleSpeedAsync(CancellationToken token = default) =>
        await GetNumberAsync("sub-speed", token) ?? 1;

    public async Task<bool> SetSubtitleSpeedAsync(double factor) =>
        _ipc is not null && factor > 0.1 && factor < 10 &&
        await _ipc.CommandAsync("set_property", "sub-speed", Math.Round(factor, 5));

    public async Task<double> GetVolumeAsync(CancellationToken token = default) =>
        await GetNumberAsync("volume", token) ?? 100;

    public async Task<bool> SetVolumeAsync(double volume) =>
        _ipc is not null && await _ipc.CommandAsync("set_property", "volume", Math.Clamp(volume, 0, 100));

    public async Task<bool> AddSubtitleAsync(string path, string title, string language = "chi")
    {
        if (_ipc is null)
        {
            return false;
        }

        await _ipc.CommandAsync("set_property", "sub-speed", 1);
        return await _ipc.CommandAsync("sub-add", path, "select", title, language);
    }

    public void UpdateBounds(int x, int y, int width, int height)
    {
        if (_hwnd == IntPtr.Zero)
        {
            return;
        }

        SetWindowPos(
            _hwnd,
            IntPtr.Zero,
            x,
            y,
            Math.Max(1, width),
            Math.Max(1, height),
            SwpNoActivate | SwpShowWindow | SwpFrameChanged);
    }

    private static IntPtr CreateChildWindow(IntPtr parent, int x, int y, int width, int height)
    {
        var style = WsChild | WsVisible | WsClipChildren | WsClipSiblings | SsBlackRect;
        var hwnd = CreateWindowExW(
            WsExNoActivate,
            "STATIC",
            string.Empty,
            style,
            x,
            y,
            Math.Max(1, width),
            Math.Max(1, height),
            parent,
            IntPtr.Zero,
            GetModuleHandleW(null),
            IntPtr.Zero);
        if (hwnd == IntPtr.Zero)
        {
            throw new Win32Exception(Marshal.GetLastWin32Error(), "创建视频宿主窗口失败。");
        }

        // Do not let clicks or focus land on mpv's render surface. A disabled
        // child still paints normally, but keyboard/mouse input goes to the
        // XAML layer that owns the transport controls and accelerators.
        EnableWindow(hwnd, false);
        SetWindowPos(hwnd, IntPtr.Zero, x, y, Math.Max(1, width), Math.Max(1, height),
            SwpNoActivate | SwpShowWindow | SwpFrameChanged);
        return hwnd;
    }

    private static string ReadLogTail(string path)
    {
        try
        {
            if (!File.Exists(path))
            {
                return string.Empty;
            }

            var lines = File.ReadAllLines(path);
            return string.Join(" | ", lines.TakeLast(6).Select(line => line.Trim()));
        }
        catch
        {
            return string.Empty;
        }
    }

    public async ValueTask DisposeAsync()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
        {
            return;
        }

        if (_ipc is not null)
        {
            try
            {
                await _ipc.RequestAsync(["quit"]).WaitAsync(TimeSpan.FromMilliseconds(500));
            }
            catch
            {
                // mpv closes the pipe while answering quit.
            }
        }

        try
        {
            if (_process is not null && !_process.HasExited)
            {
                await Task.Delay(250);
                if (!_process.HasExited)
                {
                    _process.Kill(entireProcessTree: true);
                }
            }
        }
        catch
        {
            // best-effort process cleanup
        }

        try { if (_ipc is not null) await _ipc.DisposeAsync(); } catch { }
        try { if (_hwnd != IntPtr.Zero) DestroyWindow(_hwnd); } catch { }
        _hwnd = IntPtr.Zero;
        _process?.Dispose();
        _process = null;
        _ipc = null;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateWindowExW(
        uint exStyle,
        string className,
        string windowName,
        uint style,
        int x,
        int y,
        int width,
        int height,
        IntPtr parent,
        IntPtr menu,
        IntPtr instance,
        IntPtr param);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool DestroyWindow(IntPtr hwnd);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool EnableWindow(IntPtr hwnd, [MarshalAs(UnmanagedType.Bool)] bool enable);

    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetWindowPos(
        IntPtr hwnd,
        IntPtr insertAfter,
        int x,
        int y,
        int width,
        int height,
        uint flags);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr GetModuleHandleW(string? moduleName);
}
