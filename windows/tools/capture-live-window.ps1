param(
    [Parameter(Mandatory = $true)][int]$ProcessId,
    [Parameter(Mandatory = $true)][string]$Output
)

# Captures the actual pixels of one app window from the desktop. The in-app
# RenderTargetBitmap used by SmokeRunner cannot see a MediaPlayerElement video
# surface, so this helper is used for the one live-player verification shot.

Add-Type -AssemblyName System.Drawing

if (-not ('CloudTvNativeWindowCapture' -as [type])) {
    Add-Type @'
using System;
using System.Runtime.InteropServices;

public static class CloudTvNativeWindowCapture
{
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT
    {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);

    [DllImport("user32.dll")]
    public static extern bool SetProcessDPIAware();

    [DllImport("dwmapi.dll")]
    private static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, out RECT rect, int size);

    public static RECT GetVisibleRect(IntPtr hwnd)
    {
        RECT bounds;
        // DWMWA_EXTENDED_FRAME_BOUNDS excludes the invisible resize shadow.
        if (DwmGetWindowAttribute(hwnd, 9, out bounds, Marshal.SizeOf(typeof(RECT))) == 0)
        {
            return bounds;
        }

        GetWindowRect(hwnd, out bounds);
        return bounds;
    }
}
'@
}

[CloudTvNativeWindowCapture]::SetProcessDPIAware() | Out-Null

$process = Get-Process -Id $ProcessId -ErrorAction Stop
$hwnd = $process.MainWindowHandle
if ($hwnd -eq [IntPtr]::Zero) {
    throw "Process $ProcessId has no main window handle."
}

$rect = [CloudTvNativeWindowCapture]::GetVisibleRect($hwnd)

$width = $rect.Right - $rect.Left
$height = $rect.Bottom - $rect.Top
if ($width -le 0 -or $height -le 0) {
    throw "Window has an empty rectangle: ${width}x${height}."
}

$directory = Split-Path -Parent $Output
if ($directory) {
    New-Item -ItemType Directory -Force -Path $directory | Out-Null
}

$bitmap = [System.Drawing.Bitmap]::new($width, $height)
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
try {
    $graphics.CopyFromScreen($rect.Left, $rect.Top, 0, 0, $bitmap.Size, [System.Drawing.CopyPixelOperation]::SourceCopy)
    $bitmap.Save($Output, [System.Drawing.Imaging.ImageFormat]::Png)
    "Captured ${width}x${height} window $hwnd -> $Output"
}
finally {
    $graphics.Dispose()
    $bitmap.Dispose()
}
