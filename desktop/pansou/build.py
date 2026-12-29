"""Build the desktop indexer from the same locked PanSou tree as Android."""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SHARED = ROOT / "android/pansou"
UPSTREAM = "https://github.com/fish2018/pansou.git"


def build(output: Path) -> None:
    rev = (SHARED / "REVISION").read_text(encoding="ascii").strip()
    cache = ROOT / ".tvcloud-build/pansou"
    env = dict(os.environ, CGO_ENABLED="0", GOTOOLCHAIN="local")
    env.setdefault("GOPROXY", "https://goproxy.cn|https://proxy.golang.org,direct")
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cloudtv-index-") as work:
        src = Path(work)

        def git(*args: str) -> None:
            subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=src, check=True)

        # Only use the pinned commit. Never copy generated Android files or
        # compiled objects into the desktop build.
        git("init", "-q")
        git("fetch", "--quiet", "--depth=1", str(cache) if (cache / ".git").is_dir() else UPSTREAM, rev)
        git("checkout", "--quiet", "--detach", rev)
        git("apply", str(SHARED / "atomic-32.patch"), str(SHARED / "search.patch"))
        cli = src / "cmd/cloudtv"
        cli.mkdir(parents=True)
        shutil.copyfile(HERE / "main.go", cli / "main.go")
        shutil.copyfile(SHARED / "search.go", cli / "search.go")
        for pkg in ("plugin", "service"):
            shutil.copyfile(SHARED / f"{pkg}_snapshot.go", src / pkg / "tvcloud_snapshot.go")
        (src / "util/json/adapter.go").unlink()
        shutil.copyfile(SHARED / "json.go", src / "util/json/json.go")
        subprocess.run([env.get("TVCLOUD_GO", "go"), "build", "-mod=readonly", "-trimpath",
                        "-buildvcs=false", "-ldflags=-s -w", "-o", str(output), "./cmd/cloudtv"],
                       cwd=src, env=env, check=True)
        shutil.copyfile(src / "LICENSE", output.parent / "PanSou-MIT.txt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
