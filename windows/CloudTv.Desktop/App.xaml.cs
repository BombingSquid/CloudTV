using CloudTv.Desktop.Pages;
using CloudTv.Desktop.Services;
using Microsoft.UI.Xaml;
using System.Runtime.InteropServices;

namespace CloudTv.Desktop;

public partial class App : Application
{
    public static MainWindow Shell { get; private set; } = null!;
    public static LocalStore Store { get; private set; } = null!;
    public static OnlineCatalog Online { get; private set; } = null!;
    public static PlaybackManager Playback { get; private set; } = null!;
    public static string StorageRoot { get; private set; } = null!;
#if DEBUG
    private static string? SmokeOutput { get; set; }
#endif
    private static SingleInstanceGuard? _instanceGuard;
    private static Task? _shutdownTask;

    public App()
    {
        Log("App ctor before InitializeComponent");
        InitializeComponent();
        Log("App ctor after InitializeComponent");
        UnhandledException += (_, e) =>
        {
            Log("UnhandledException: " + e.Exception.GetType().Name);
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        Log("OnLaunched enter");
        try
        {
            Launch();
            Log("OnLaunched completed");
        }
        catch (Exception ex)
        {
            Log("OnLaunched exception: " + ex.GetType().Name);
            var message = ex is UnauthorizedAccessException or IOException
                ? "无法访问本机用户目录。请检查可用空间和写入权限后重试。"
                : "CloudTV 启动失败。请检查程序文件是否完整，再重新启动。";
            MessageBoxW(IntPtr.Zero, message, "CloudTV", 0x00000010);
            Environment.Exit(1);
        }
    }

    private static void Launch()
    {
        var storageRoot = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CloudTV");
        var profile = "main";
#if DEBUG
        var commandLine = Environment.GetCommandLineArgs();
        var smokeIndex = Array.IndexOf(commandLine, "--smoke");
        if (smokeIndex >= 0)
        {
            profile = "smoke";
            storageRoot = Path.Combine(storageRoot, profile);
            SmokeOutput = smokeIndex + 1 < commandLine.Length && !commandLine[smokeIndex + 1].StartsWith("--")
                ? commandLine[smokeIndex + 1]
                : Path.Combine(storageRoot, "output");
        }
#endif
        _instanceGuard = SingleInstanceGuard.TryAcquire(profile);
        if (_instanceGuard is null)
        {
            MessageBoxW(IntPtr.Zero, "CloudTV 已经在运行。请切换到已打开的窗口。", "CloudTV", 0x00000040 | 0x00010000);
            Environment.Exit(0);
            return;
        }

#if DEBUG
        if (SmokeOutput is not null)
        {
            ResetSmokeProfile(storageRoot);
        }
#endif
        Directory.CreateDirectory(storageRoot);
        StorageRoot = storageRoot;
        DiagnosticsLog.SetDirectory(Path.Combine(storageRoot, "logs"));
        Store = new LocalStore(storageRoot);
        Online = new OnlineCatalog(Path.Combine(storageRoot, "online-cache.json"));
        Playback = new PlaybackManager();
        Log("Catalog and store loaded");

        Shell = new MainWindow();
        Log("MainWindow constructed");
        Shell.Activate();
        Log("Window activated");
        Shell.Navigate("home");
        Log("Navigated home");

#if DEBUG
        if (SmokeOutput is not null)
        {
            _ = RunSmokeAsync();
        }
#endif
    }

    /// <summary>
    /// Stops the active playback and long-lived services without blocking the UI
    /// thread. MainWindow's AppWindow.Closing handler awaits this before it
    /// lets the window close.
    /// </summary>
    public static Task ShutdownAsync()
    {
        if (_shutdownTask is not null)
        {
            return _shutdownTask;
        }

        var completion = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        _shutdownTask = completion.Task;
        _ = CompleteShutdownAsync(completion);
        return _shutdownTask;
    }

    private static async Task CompleteShutdownAsync(TaskCompletionSource completion)
    {
        try
        {
            if (Shell?.RootFrameControl.Content is PlayerPage player)
            {
                try
                {
                    await player.ShutdownAsync().WaitAsync(TimeSpan.FromSeconds(8));
                }
                catch (Exception ex)
                {
                    Log("Shutdown player cleanup failed: " + ex.GetType().Name);
                }
            }

            try
            {
                await Playback.DisposeAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(4));
            }
            catch (Exception ex)
            {
                Log("Shutdown playback manager cleanup failed: " + ex.GetType().Name);
            }

            try
            {
                await TorrentStreamService.Shared.DisposeAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(4));
            }
            catch (Exception ex)
            {
                Log("Shutdown torrent cleanup failed: " + ex.GetType().Name);
            }

            try
            {
                await Store.FlushAsync().WaitAsync(TimeSpan.FromSeconds(2));
            }
            catch (Exception ex)
            {
                Log("Shutdown state flush failed: " + ex.GetType().Name);
            }

            await DiagnosticsLog.FlushAsync(TimeSpan.FromSeconds(1));
        }
        finally
        {
            completion.TrySetResult();
        }
    }

#if DEBUG
    private static void ResetSmokeProfile(string directory)
    {
        try
        {
            if (!Directory.Exists(directory))
            {
                return;
            }

            foreach (var file in new[]
                     {
                         "state.json", "state.json.tmp", "state.json.bak",
                         "online-cache.json", "online-cache.json.tmp",
                     })
            {
                var path = Path.Combine(directory, file);
                if (File.Exists(path))
                {
                    File.Delete(path);
                }
            }

            foreach (var stale in Directory.EnumerateFiles(directory, "state.json.corrupt-*"))
            {
                File.Delete(stale);
            }

            foreach (var folder in new[] { "torrents", ".engine" })
            {
                var path = Path.Combine(directory, folder);
                if (Directory.Exists(path))
                {
                    Directory.Delete(path, recursive: true);
                }
            }
        }
        catch
        {
            // A stale smoke profile is harmless; the new run overwrites it.
        }
    }

    private static async Task RunSmokeAsync()
    {
        try
        {
            await SmokeRunner.RunAsync(Shell, SmokeOutput!);
            await ShutdownAsync();
            Environment.Exit(0);
        }
        catch (Exception ex)
        {
            Log("Smoke failed: " + ex.GetType().Name);
            try
            {
                Directory.CreateDirectory(SmokeOutput!);
                File.WriteAllText(Path.Combine(SmokeOutput!, "smoke-error.txt"), ex.GetType().Name);
            }
            catch
            {
                // already logged
            }

            await ShutdownAsync();
            Environment.Exit(1);
        }
    }

#endif

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    public static void Log(string message)
    {
        DiagnosticsLog.Write(message);
    }
}
