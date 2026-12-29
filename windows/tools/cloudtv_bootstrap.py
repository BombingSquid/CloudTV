"""Initialize the same private directory layout used by the PyInstaller build."""
import ctypes
import os
from pathlib import Path
import runpy
import sys
import traceback

ROOT = Path(__file__).resolve().parent
sys.frozen = True
sys._MEIPASS = str(ROOT)

try:
    runpy.run_path(str(ROOT / "windows-startup.py"))
    qt = ROOT / "PySide6"
    # Keep private library directories registered until process exit.
    directories = [os.add_dll_directory(str(qt)), os.add_dll_directory(str(ROOT / "shiboken6"))]
    os.environ["QT_PLUGIN_PATH"] = str(qt / "plugins")
    os.environ["QTWEBENGINEPROCESS_PATH"] = str(qt / "QtWebEngineProcess.exe")
    os.environ["QTWEBENGINE_RESOURCES_PATH"] = str(qt / "resources")
    os.environ["QTWEBENGINE_LOCALES_PATH"] = str(qt / "translations/qtwebengine_locales")
    from cloudtv.__main__ import main

    raise SystemExit(main())
except Exception as error:
    traceback.print_exc()
    message = f"CloudTV 启动失败（{type(error).__name__}）。请确认安装完整并检查显卡驱动。"
    ctypes.windll.user32.MessageBoxW(None, message, "CloudTV", 0x10)
    raise SystemExit(1)
