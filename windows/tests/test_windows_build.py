"""Offline checks for the Windows deployment recipe. No GUI, network or publishing."""
from hashlib import file_digest
import json
from pathlib import Path
import runpy
import tempfile
import unittest

WINDOWS = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(WINDOWS / "tools/freeze.py"))
PLAYER = runpy.run_path(str(WINDOWS / "tools/prepare-mpv.py"))
CROSS = runpy.run_path(str(WINDOWS / "tools/cross_build.py"))


class WindowsDeployment(unittest.TestCase):
    def test_windows_entry_and_runtime_paths(self):
        repo = WINDOWS.parent
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            args = BUILD["arguments"]("Release", work, work)
        self.assertEqual(args[-1], str(repo / "desktop/cloudtv/__main__.py"))
        self.assertIn("--windowed", args)
        self.assertNotIn("--console", args)
        paths = {args[i + 1] for i, flag in enumerate(args) if flag == "--paths"}
        for folder in ("desktop", "macos", "android/overlay/python", "."):
            self.assertIn(str(repo / folder), paths)
        self.assertIn("cloudtv.subtitle_files", args)
        self.assertIn("--version-file", args)
        self.assertIn(f"{repo / 'VERSION'}:.", args)
        for asset in ("wordmark.png", "featured.json"):
            self.assertIn(f"{repo / 'assets' / asset}:assets", args)
        self.assertEqual(args[args.index("--collect-binaries") + 1], "onnxruntime")
        self.assertIn(f"{repo / 'desktop/ui'}:{Path('desktop/ui')}", args)
        for binary in ("pansou.exe", "libmpv-2.dll", "vulkan-1.dll"):
            self.assertIn(f"{work / 'bin' / binary}:bin", args)
        self.assertNotIn("mpv.exe", " ".join(args))

    def test_cross_build_embeds_the_shared_client(self):
        copied = {dest: source for source, dest in CROSS["project_files"]()}
        self.assertEqual(copied[Path("VERSION")], WINDOWS.parent / "VERSION")
        self.assertEqual(BUILD["VERSION"], (WINDOWS.parent / "VERSION").read_text(encoding="ascii").strip())
        self.assertEqual(copied[Path("cloudtv/__main__.py")], BUILD["ENTRY"])
        self.assertIn(Path("cloudtv/subtitle_files.py"), copied)
        self.assertIn(Path("cloudtv_bootstrap.py"), copied)
        self.assertIn(Path("cloudtv_macos/service.py"), copied)
        self.assertNotIn(Path("cloudtv_macos/__main__.py"), copied)
        self.assertIn(Path("desktop/ui/index.html"), copied)
        for asset in BUILD["ASSETS"]:
            self.assertEqual(copied[asset], WINDOWS.parent / asset)
        self.assertTrue(all(path.is_file() for path in copied.values()))

    def test_runtime_file_selection(self):
        include = CROSS["runtime_file"]
        self.assertEqual(include("pywin32", "pywin32_system32/pywintypes312.dll"), "pywintypes312.dll")
        self.assertEqual(include("pywin32", "win32/win32crypt.pyd"), "win32crypt.pyd")
        for path in ("PySide6/QtWebEngineProcess.exe", "PySide6/plugins/platforms/qwindows.dll"):
            self.assertEqual(include("pyside6-essentials", path), path)
        self.assertIsNone(include("pyside6-essentials", "PySide6/designer.exe"))
        self.assertIsNone(include("pyside6-essentials", "PySide6/support/__pycache__/deprecated.cpython-310.pyc"))
        self.assertIsNone(include("numpy", "numpy/tests/test_core.py"))
        with self.assertRaises(ValueError):
            include("test", "../unsafe")

    def test_matcher_data_matches_the_verified_runtime(self):
        data = list(BUILD["matcher_data"]())
        bundle = BUILD["OVERLAY"] / "assets/tvcloud-matcher"
        self.assertIn((bundle, Path("assets/tvcloud-matcher")), data)
        scripts = {Path(dest) / path.name: path for path, dest in data if path.is_file()}
        self.assertFalse(any("__pycache__" in path.parts for path, _ in data))
        manifest = json.loads((bundle / "verification.json").read_text(encoding="utf-8"))
        for name, expected in manifest["runtime"].items():
            if name in {"scripts/approved613.py", "scripts/portable613.py"}:
                continue
            if name.startswith("scripts/"):
                relative = Path(name).name
                prefix = "." if relative in {"matching.py", "episodes.py", "hanzi.py"} else "matcher613"
                path = scripts[Path(prefix) / relative]
            else:
                path = bundle / name
            with path.open("rb") as stream:
                self.assertEqual(file_digest(stream, "sha256").hexdigest(), expected, name)

    def test_shared_ui_and_notices(self):
        repo = WINDOWS.parent
        BUILD["check_ui"](repo / BUILD["UI"])
        paths = [BUILD["ENTRY"], *BUILD["LICENSES"], *(repo / path for path in BUILD["ASSETS"])]
        for path in paths:
            self.assertTrue(path.is_file() and path.stat().st_size, path)

    def test_linked_assets_must_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            ui = Path(tmp)
            (ui / "index.html").write_text(
                '<script src="qrc:///qtwebchannel/qwebchannel.js"></script>'
                '<link rel="stylesheet" href="app.css"><script src="app.js"></script>', encoding="utf-8")
            (ui / "app.css").touch()
            with self.assertRaisesRegex(SystemExit, "app.js"):
                BUILD["check_ui"](ui)
            (ui / "app.js").touch()
            BUILD["check_ui"](ui)

    def test_reject_stale_winui_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "CloudTV.exe").write_bytes(b"old")
            with self.assertRaisesRegex(SystemExit, "python312.dll"):
                BUILD["verify"](folder)

    def test_corrupt_player_archive_is_rejected_before_extraction(self):
        import os
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.7z"
            path.write_bytes(b"incorrect")
            with patch.dict(os.environ, {"CLOUDTV_MPV_ARCHIVE": str(path)}):
                with self.assertRaisesRegex(SystemExit, "Unexpected archive SHA-256"):
                    PLAYER["archive"](path.parent, "CLOUDTV_MPV_ARCHIVE", PLAYER["MPV_URL"], PLAYER["MPV_HASH"])

    def test_installer_and_runtime_share_guard(self):
        mutex = r"Local\CloudTV.Windows.main"
        installer = (WINDOWS / "installer/CloudTV.nsi").read_text(encoding="utf-8")
        self.assertIn(mutex, installer)
        self.assertIn(mutex, (WINDOWS / "tools/windows-startup.py").read_text(encoding="utf-8"))
        self.assertNotIn("RMDir /r", installer)
        self.assertIn('!include "${REMOVE_FILES}"', installer)
        self.assertNotIn("WebView2", installer)


if __name__ == "__main__":
    unittest.main()
