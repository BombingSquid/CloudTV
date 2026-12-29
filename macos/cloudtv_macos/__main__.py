"""Run the same CloudTV entry point used by both desktop installers."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "desktop"))
from cloudtv.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
