"""Both desktop platforms launch the same UI, player and source adapters."""
import os
import sys
from pathlib import Path

import certifi
from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from cloudtv import ROOT, VERSION
from cloudtv.state import State


def load_video_library():
    path = os.environ.get("PATH", "")
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        native = str(ROOT / "bin")
        os.environ["PATH"] = native
        # Keep the directory registered while libmpv loads its dependencies.
        global binaries
        binaries = os.add_dll_directory(native)
    if sys.platform == "darwin":
        if getattr(sys, "frozen", False):
            libraries = [str(ROOT / "bin"), "/usr/lib"]
        else:
            libraries = ["/opt/homebrew/lib", "/usr/local/lib", "/usr/lib"]
            if custom := os.environ.get("CLOUDTV_LIBMPV"):
                libraries.insert(0, str(Path(custom).resolve().parent))
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = os.pathsep.join(libraries)
        # Finder does not include Homebrew binaries for optional external playback.
        path += os.pathsep + "/opt/homebrew/bin:/usr/local/bin"
    try:
        import mpv  # noqa: F401
    finally:
        os.environ["PATH"] = path


def main():
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("QSG_RHI_BACKEND", "opengl")
    from cloudtv.player import configure_opengl
    configure_opengl()
    if sys.platform == "win32":
        try:
            import onnxruntime
            onnxruntime.disable_telemetry_events()
        except (ImportError, OSError):
            # The catalog and deterministic matching work without an inference runtime.
            pass
    app = QApplication(sys.argv[:1])
    app.setApplicationName("CloudTV")
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(QIcon(str(ROOT / "android/overlay/res/mipmap-xxxhdpi/ic_launcher.png")))
    data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)) / "desktop"
    try:
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        guard = QLockFile(str(data / "instance.lock"))
        guard.setStaleLockTime(0)
        if not guard.tryLock(100):
            QMessageBox.information(None, "CloudTV", "应用已经打开，或本机资料目录不可写。")
            return 1
        load_video_library()
        from cloudtv.plugins import register_sandbox
        register_sandbox(app)
        from cloudtv.window import Window
        window = Window(State(data))
    except (OSError, ImportError, ValueError, RuntimeError):
        if os.getenv("CLOUDTV_UI_DEBUG") == "1":
            raise
        QMessageBox.critical(None, "无法启动 CloudTV", "请检查资料目录、libmpv 与应用组件是否完整。")
        return 1
    app.aboutToQuit.connect(window.runtime.close)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
