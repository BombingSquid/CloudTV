"""CloudTV shared desktop client."""
from pathlib import Path
import sys

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
VERSION = (ROOT / "VERSION").read_text(encoding="ascii").strip()
UI = ROOT / "desktop/ui"
if not getattr(sys, "frozen", False):
    sys.path[:0] = [str(ROOT / "android/overlay/python"), str(ROOT / "macos"), str(ROOT)]

