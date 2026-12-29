"""Windows-only preflight for the verified venv. No GUI, media, account or network."""
import os
from pathlib import Path
import sys
import sysconfig
import tempfile


def check_inference():
    from cloudtv_macos.bridge import DesktopBridge
    import grey_matcher
    import onnxruntime

    onnxruntime.disable_telemetry_events()
    matcher = grey_matcher.ApprovedMatcher(DesktopBridge.matcherAssetDir())
    record = grey_matcher.build_record(
        {"name": "云端示例 2025.mkv", "size": 1 << 30}, ["示例影片"], "2025", None, None, "", False,
    )
    result, = matcher.score_records([record], pre_routed=["title_mismatch"])
    if result["error"] or not 0 < result["p_match"] < 1:
        raise SystemExit("The v6.13 matcher could not score an offline sample.")
    print(f"Verified v{grey_matcher.VERSION} source matcher and CPU inference.")


def check(native: Path):
    if sysconfig.get_platform() != "win-amd64":
        raise SystemExit("Native preflight requires Windows x64.")
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "desktop"))
    qt = Path(sysconfig.get_path("platlib")) / "PySide6"
    with os.add_dll_directory(native), os.add_dll_directory(qt):
        original = os.environ.get("PATH", "")
        try:
            os.environ["PATH"] = str(native)
            import mpv
        finally:
            os.environ["PATH"] = original
        if Path(mpv.backend._name).resolve() != native / "libmpv-2.dll" or mpv.MPV_VERSION[0] != 2:
            raise SystemExit("The Python player did not load the verified libmpv API.")

        from cloudtv.window import Window
        from cloudtv_macos.bridge import DesktopVault
        import libtorrent

        check_inference()
        with tempfile.TemporaryDirectory() as temporary:
            vault = DesktopVault(Path(temporary))
            probe = vault.seal("build", "CloudTV")
            if vault.unseal("build", probe) != "CloudTV":
                raise SystemExit("Windows DPAPI round trip failed.")
        print(f"Desktop {Window.__name__}, DPAPI, libtorrent {libtorrent.version}, libmpv {mpv.MPV_VERSION} OK")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
