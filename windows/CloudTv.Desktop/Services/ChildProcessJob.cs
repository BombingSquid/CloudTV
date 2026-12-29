using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace CloudTv.Desktop.Services;

/// <summary>
/// Keeps every child process in one Windows Job Object configured with
/// KILL_ON_JOB_CLOSE. When CloudTV exits (normally, via Environment.Exit or
/// after a crash) the OS closes the job handle and terminates anything left:
/// mpv, the subtitle-alignment mpv and the PanSou sidecar.
/// </summary>
internal static class ChildProcessJob
{
    private const uint JobObjectExtendedLimitInformation = 9;
    private const uint JobObjectLimitKillOnJobClose = 0x00002000;

    private static readonly object Gate = new();
    private static SafeFileHandle? _job;
    private static bool _unavailable;

    public static void Attach(Process process)
    {
        try
        {
            var job = EnsureJob();
            if (job is null)
            {
                return;
            }

            if (!AssignProcessToJobObject(job, process.Handle))
            {
                var error = Marshal.GetLastWin32Error();
                App.Log($"ChildProcessJob: AssignProcessToJobObject failed (error {error}) for pid {process.Id}");
            }
        }
        catch (Exception ex)
        {
            // The job object is a safety net. Never let it break playback.
            App.Log("ChildProcessJob: attach failed: " + ex.GetType().Name);
        }
    }

    private static SafeFileHandle? EnsureJob()
    {
        lock (Gate)
        {
            if (_job is not null)
            {
                return _job;
            }

            if (_unavailable)
            {
                return null;
            }

            var handle = CreateJobObjectW(IntPtr.Zero, null);
            if (handle == IntPtr.Zero)
            {
                _unavailable = true;
                App.Log($"ChildProcessJob: CreateJobObject failed (error {Marshal.GetLastWin32Error()})");
                return null;
            }

            var job = new SafeFileHandle(handle, ownsHandle: true);
            var info = new ExtendedLimitInformation
            {
                BasicLimitInformation = new JobObjectBasicLimitInformation
                {
                    LimitFlags = JobObjectLimitKillOnJobClose,
                },
            };
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, ref info,
                    (uint)Marshal.SizeOf<ExtendedLimitInformation>()))
            {
                App.Log($"ChildProcessJob: SetInformationJobObject failed (error {Marshal.GetLastWin32Error()})");
                job.Dispose();
                _unavailable = true;
                return null;
            }

            _job = job;
            return _job;
        }
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern IntPtr CreateJobObjectW(IntPtr jobAttributes, string? name);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(
        SafeFileHandle job,
        uint infoClass,
        ref ExtendedLimitInformation info,
        uint length);

    [StructLayout(LayoutKind.Sequential)]
    private struct JobObjectBasicLimitInformation
    {
        public long PerProcessUserTimeLimit;
        public long PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize;
        public UIntPtr MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass;
        public uint SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IoCounters
    {
        public ulong ReadOperationCount;
        public ulong WriteOperationCount;
        public ulong OtherOperationCount;
        public ulong ReadTransferCount;
        public ulong WriteTransferCount;
        public ulong OtherTransferCount;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ExtendedLimitInformation
    {
        public JobObjectBasicLimitInformation BasicLimitInformation;
        public IoCounters IoInfo;
        public UIntPtr ProcessMemoryLimit;
        public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed;
        public UIntPtr PeakJobMemoryUsed;
    }
}
