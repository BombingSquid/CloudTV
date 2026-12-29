"""Keep the NSIS install/uninstall guard live until Windows closes the process."""
import ctypes
from ctypes import wintypes
import sys


def guard_install():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    # This non-inheritable handle is closed automatically at process exit.
    ctypes.set_last_error(0)
    if not create(None, False, r"Local\CloudTV.Windows.main"):
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        message = ctypes.windll.user32.MessageBoxW
        message.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
        message(None, "请先关闭正在运行的 CloudTV 或安装程序。", "CloudTV", 0x40)
        raise SystemExit(1)


if "--multiprocessing-fork" not in sys.argv:
    guard_install()
