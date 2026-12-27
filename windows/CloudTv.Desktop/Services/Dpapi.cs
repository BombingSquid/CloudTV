using System.ComponentModel;
using System.Runtime.InteropServices;

namespace CloudTv.Desktop.Services;

/// <summary>
/// DPAPI wrapper (CurrentUser scope, app-bound entropy) for cloud session
/// cookies. No extra NuGet package: crypt32's CryptProtectData has been part
/// of Windows since XP and works in unpackaged WinUI apps.
/// </summary>
internal static class Dpapi
{
    private const int CryptProtectUiForbidden = 0x1;
    private static readonly byte[] Entropy = "CloudTV.CloudSession.v1"u8.ToArray();

    public static byte[] Protect(byte[] plaintext) => Transform(plaintext, protect: true);

    public static byte[] Unprotect(byte[] protectedBytes) => Transform(protectedBytes, protect: false);

    private static byte[] Transform(byte[] input, bool protect)
    {
        if (input.Length == 0)
        {
            return [];
        }

        var inputBlob = new DataBlob
        {
            cbData = input.Length,
            pbData = Marshal.AllocHGlobal(input.Length),
        };
        var entropyHandle = GCHandle.Alloc(Entropy, GCHandleType.Pinned);
        var entropyBlob = new DataBlob
        {
            cbData = Entropy.Length,
            pbData = entropyHandle.AddrOfPinnedObject(),
        };
        DataBlob outputBlob = default;
        try
        {
            Marshal.Copy(input, 0, inputBlob.pbData, input.Length);
            var ok = protect
                ? CryptProtectData(
                    ref inputBlob, "CloudTV cloud session", ref entropyBlob,
                    IntPtr.Zero, IntPtr.Zero, CryptProtectUiForbidden, out outputBlob)
                : CryptUnprotectData(
                    ref inputBlob, IntPtr.Zero, ref entropyBlob,
                    IntPtr.Zero, IntPtr.Zero, CryptProtectUiForbidden, out outputBlob);
            if (!ok)
            {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }

            var result = new byte[outputBlob.cbData];
            Marshal.Copy(outputBlob.pbData, result, 0, result.Length);
            return result;
        }
        finally
        {
            Marshal.FreeHGlobal(inputBlob.pbData);
            entropyHandle.Free();
            if (outputBlob.pbData != IntPtr.Zero)
            {
                LocalFree(outputBlob.pbData);
            }
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct DataBlob
    {
        public int cbData;
        public IntPtr pbData;
    }

    [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CryptProtectData(
        ref DataBlob dataIn,
        string? dataDescription,
        ref DataBlob optionalEntropy,
        IntPtr reserved,
        IntPtr promptStruct,
        int flags,
        out DataBlob dataOut);

    [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CryptUnprotectData(
        ref DataBlob dataIn,
        IntPtr dataDescription,
        ref DataBlob optionalEntropy,
        IntPtr reserved,
        IntPtr promptStruct,
        int flags,
        out DataBlob dataOut);

    [DllImport("kernel32.dll")]
    private static extern IntPtr LocalFree(IntPtr memory);
}
