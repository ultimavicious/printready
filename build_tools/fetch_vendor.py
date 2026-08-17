"""Download the Real-ESRGAN ncnn-vulkan binary + models into ``vendor/``.

Run once after cloning, and again from the build scripts before packaging:

    python -m build_tools.fetch_vendor            # this platform
    python -m build_tools.fetch_vendor --all      # every platform (for CI)

The binary is ~7 MB and the three bundled models ~70 MB together, which is why
they are fetched rather than committed.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

RELEASE = "v0.2.5.0"
BUILD = "20220424"
BASE = f"https://github.com/xinntao/Real-ESRGAN/releases/download/{RELEASE}"

ASSETS = {
    "macos": f"realesrgan-ncnn-vulkan-{BUILD}-macos.zip",
    "windows": f"realesrgan-ncnn-vulkan-{BUILD}-windows.zip",
    "linux": f"realesrgan-ncnn-vulkan-{BUILD}-ubuntu.zip",
}

VENDOR = Path(__file__).resolve().parent.parent / "vendor" / "realesrgan"


def current_platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def download(url: str, destination: Path) -> Path:
    print(f"  fetching {url}")
    try:
        with urllib.request.urlopen(url, timeout=180) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code} fetching {url}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(
            f"Could not reach {url}: {exc}\n"
            "Check your network, or download the zip manually and unzip it into "
            f"{VENDOR}"
        ) from exc
    destination.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    print(f"  {len(payload) / 1e6:.1f} MB  sha256={digest[:16]}...")
    return destination


def install(target_platform: str, into: Path) -> None:
    asset = ASSETS[target_platform]
    into.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as workdir:
        archive = download(f"{BASE}/{asset}", Path(workdir) / asset)
        extracted = Path(workdir) / "x"
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(extracted)

        # Some releases nest everything one level deep, some do not.
        roots = [extracted]
        nested = [p for p in extracted.iterdir() if p.is_dir()]
        if len(nested) == 1 and not any(extracted.glob("realesrgan-ncnn-vulkan*")):
            roots = [nested[0]]

        moved = 0
        for root in roots:
            for item in root.iterdir():
                if item.name.startswith((".", "__MACOSX")):
                    continue
                destination = into / item.name
                if destination.exists():
                    shutil.rmtree(destination) if destination.is_dir() else destination.unlink()
                shutil.move(str(item), str(destination))
                moved += 1

        if not moved:
            raise SystemExit(f"Archive {asset} did not contain the expected files.")

    for binary in into.glob("realesrgan-ncnn-vulkan*"):
        if binary.is_file():
            binary.chmod(0o755)
            if sys.platform == "darwin":
                # Release zips carry a quarantine flag that blocks execution.
                import subprocess

                subprocess.run(
                    ["xattr", "-dr", "com.apple.quarantine", str(binary)],
                    check=False,
                    capture_output=True,
                )
            print(f"  installed {binary}")

    models = into / "models"
    if models.is_dir():
        names = sorted({p.stem for p in models.glob("*.param")})
        print(f"  models: {', '.join(names) or 'none found'}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--all", action="store_true", help="fetch binaries for every platform"
    )
    parser.add_argument(
        "--platform", choices=sorted(ASSETS), help="fetch for a specific platform"
    )
    args = parser.parse_args()

    if args.all:
        targets = sorted(ASSETS)
    elif args.platform:
        targets = [args.platform]
    else:
        targets = [current_platform()]

    for target in targets:
        print(f"Real-ESRGAN [{target}] -> {VENDOR if len(targets) == 1 else VENDOR.parent / target}")
        install(target, VENDOR if len(targets) == 1 else VENDOR.parent / target)

    print("\nDone. Verify with:  printready doctor")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
