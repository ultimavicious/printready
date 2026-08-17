#!/usr/bin/env bash
# Build PrintReady.app for macOS.
#
#   ./build_tools/build_macos.sh
#
# Output: dist/PrintReady.app  and  dist/PrintReady-<version>-macos.dmg
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
VERSION="$(python3 -c 'import re,pathlib; print(re.search(r"\"(.*?)\"", [l for l in pathlib.Path("printready/__init__.py").read_text().splitlines() if "__version__" in l][0]).group(1))')"

PYTHON="${PYTHON:-python3}"
if [[ -x ".venv/bin/python" ]]; then
    PYTHON=".venv/bin/python"
fi

echo "==> Building PrintReady ${VERSION} with ${PYTHON}"

echo "==> Checking build dependencies"
"$PYTHON" -m pip install --quiet --upgrade pyinstaller PySide6 Pillow numpy vtracer

echo "==> Fetching Real-ESRGAN binary"
"$PYTHON" -m build_tools.fetch_vendor

echo "==> Running tests"
"$PYTHON" -m pytest -q

echo "==> Cleaning previous build"
rm -rf build dist

echo "==> Running PyInstaller"
"$PYTHON" -m PyInstaller build_tools/printready.spec --noconfirm --clean

APP="dist/PrintReady.app"
if [[ ! -d "$APP" ]]; then
    echo "ERROR: $APP was not produced." >&2
    exit 1
fi

# The vendored binary arrives from a downloaded zip and carries a quarantine
# flag; strip it so the app can execute it without a Gatekeeper prompt.
xattr -cr "$APP" || true

echo "==> Ad-hoc signing"
# Replace '-' with your Developer ID to ship outside your own machine:
#   codesign --deep --force --options runtime --sign "Developer ID Application: NAME (TEAMID)" "$APP"
codesign --force --deep --sign - "$APP" 2>/dev/null || \
    echo "    (ad-hoc signing failed; the app still runs locally)"

echo "==> Verifying the bundle launches"
"$APP/Contents/MacOS/PrintReady" doctor >/dev/null 2>&1 && \
    echo "    doctor ran OK" || \
    echo "    WARNING: 'doctor' did not run cleanly inside the bundle"

echo "==> Building DMG"
DMG="dist/PrintReady-${VERSION}-macos.dmg"
rm -f "$DMG"
STAGING="$(mktemp -d)"
cp -R "$APP" "$STAGING/"
ln -s /Applications "$STAGING/Applications"
hdiutil create -volname "PrintReady ${VERSION}" -srcfolder "$STAGING" \
    -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGING"

echo ""
echo "Done."
echo "  App: $ROOT/$APP"
echo "  DMG: $ROOT/$DMG"
echo "  Size: $(du -sh "$APP" | cut -f1)"
echo ""
echo "Remember: users still need Ghostscript for CMYK conversion, EPS"
echo "validation and previews. See README for install instructions."
