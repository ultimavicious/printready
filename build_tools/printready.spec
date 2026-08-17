# PyInstaller spec for PrintReady.
#
#   pyinstaller build_tools/printready.spec --noconfirm
#
# Bundles the Real-ESRGAN ncnn binary and its models from vendor/. Ghostscript
# is deliberately NOT bundled -- see README, "Why Ghostscript is not bundled".

import sys
from pathlib import Path

# SPECPATH is injected by PyInstaller and points at this file's directory.
ROOT = Path(SPECPATH).parent
VENDOR = ROOT / "vendor" / "realesrgan"

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"

binaries = []
datas = []

# The user guide travels with the app: an emailed PDF gets lost, one in the
# Start Menu does not.
for guide in ("PrintReady-Handbook.pdf", "PrintReady-Handbook.docx"):
    guide_path = ROOT / "docs" / guide
    if guide_path.is_file():
        datas.append((str(guide_path), "docs"))

# Real-ESRGAN binary + models. The binary goes in as a *binary* so PyInstaller
# fixes up its permissions and (on macOS) leaves its signature intact.
if VENDOR.is_dir():
    exe_name = "realesrgan-ncnn-vulkan" + (".exe" if IS_WINDOWS else "")
    exe_path = VENDOR / exe_name
    if exe_path.is_file():
        binaries.append((str(exe_path), "vendor/realesrgan"))

    models = VENDOR / "models"
    if models.is_dir():
        for model_file in sorted(models.glob("*")):
            if model_file.is_file():
                datas.append((str(model_file), "vendor/realesrgan/models"))

    # Windows ships the Vulkan loader alongside the binary.
    for extra in VENDOR.glob("*.dll"):
        binaries.append((str(extra), "vendor/realesrgan"))
else:
    print(
        "WARNING: vendor/realesrgan is missing. Run\n"
        "    python -m build_tools.fetch_vendor\n"
        "before building, or the app will ship without AI upscaling.",
        file=sys.stderr,
    )

a = Analysis(
    [str(ROOT / "printready" / "__main__.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=["vtracer", "PIL._tkinter_finder"],
    hookspath=[],
    runtime_hooks=[],
    # Trimming these keeps the bundle near 170 MB instead of 400 MB.
    excludes=[
        "tkinter", "matplotlib", "scipy", "pandas", "IPython",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtDataVisualization",
        "PySide6.QtMultimedia", "PySide6.QtQuick", "PySide6.QtQml",
        "PySide6.QtNetwork", "PySide6.QtSql", "PySide6.QtTest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

icon_path = ROOT / "build_tools" / ("icon.ico" if IS_WINDOWS else "icon.icns")
icon = str(icon_path) if icon_path.exists() else None

# The windowed app. On Windows this is a GUI-subsystem binary, which means it
# has no stdout at all -- see the console executable below.
exe_gui = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PrintReady",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=IS_MACOS,   # lets users drop files on the Dock icon
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
)

targets = [exe_gui]

if IS_WINDOWS:
    # A GUI-subsystem exe on Windows is detached from the console: running
    # `PrintReady.exe doctor` would print nothing at all, silently breaking the
    # CLI. So Windows gets a second, console-subsystem binary sharing the same
    # entry point. macOS needs no equivalent -- invoking the binary inside the
    # .app bundle keeps the calling terminal's stdout.
    targets.append(
        EXE(
            pyz,
            a.scripts,
            [],
            exclude_binaries=True,
            name="printready-cli",
            debug=False,
            strip=False,
            upx=False,
            console=True,
            icon=icon,
        )
    )

coll = COLLECT(
    *targets,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="PrintReady",
)

if IS_MACOS:
    app = BUNDLE(
        coll,
        name="PrintReady.app",
        icon=icon,
        bundle_identifier="com.printready.app",
        info_plist={
            "CFBundleName": "PrintReady",
            "CFBundleDisplayName": "PrintReady",
            "CFBundleShortVersionString": "1.0.0",
            "CFBundleVersion": "1.0.0",
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Image",
                    "CFBundleTypeRole": "Editor",
                    "LSItemContentTypes": [
                        "public.png", "public.jpeg", "public.tiff",
                        "org.webmproject.webp", "com.microsoft.bmp",
                    ],
                }
            ],
        },
    )
