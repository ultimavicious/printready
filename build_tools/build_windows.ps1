# Build PrintReady.exe for Windows.
#
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#
# Output: dist\PrintReady\PrintReady.exe  (plus a zip alongside it)

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

$python = "python"
if (Test-Path ".venv\Scripts\python.exe") { $python = ".venv\Scripts\python.exe" }

$version = & $python -c "import printready; print(printready.__version__)"
if ($LASTEXITCODE -ne 0) { throw "Could not read the version; run this from the repo root." }
Write-Host "==> Building PrintReady $version with $python"

Write-Host "==> Checking build dependencies"
& $python -m pip install --quiet --upgrade pyinstaller PySide6 Pillow numpy vtracer

Write-Host "==> Fetching Real-ESRGAN binary"
& $python -m build_tools.fetch_vendor

Write-Host "==> Running tests"
& $python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw "Tests failed" }

Write-Host "==> Cleaning previous build"
Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue

Write-Host "==> Running PyInstaller"
& $python -m PyInstaller packaging\printready.spec --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$exe = "dist\PrintReady\PrintReady.exe"
$cli = "dist\PrintReady\printready-cli.exe"
if (-not (Test-Path $exe)) { throw "$exe was not produced." }
if (-not (Test-Path $cli)) { throw "$cli was not produced." }

# Verify against the console binary: PrintReady.exe is GUI-subsystem and has no
# stdout to capture, so it could never prove anything here.
Write-Host "==> Verifying the bundle launches"
$report = & $cli doctor 2>&1 | Out-String
if ($LASTEXITCODE -eq 0 -and $report -match "PrintReady environment check") {
    Write-Host "    doctor ran OK"
    if ($report -match "Ghostscript\s+OK") { Write-Host "    Ghostscript found" }
    else { Write-Host "    NOTE: Ghostscript not found on this machine (see README)" }
    if ($report -match "Real-ESRGAN\s+OK") { Write-Host "    Real-ESRGAN bundled OK" }
    else { throw "Real-ESRGAN was not bundled - run: $python -m build_tools.fetch_vendor" }
} else {
    throw "'doctor' did not run cleanly inside the bundle"
}

Write-Host "==> Zipping"
$zip = "dist\PrintReady-$version-windows.zip"
Compress-Archive -Path "dist\PrintReady\*" -DestinationPath $zip -Force

$size = "{0:N0} MB" -f ((Get-ChildItem -Recurse "dist\PrintReady" | Measure-Object -Sum Length).Sum / 1MB)
Write-Host ""
Write-Host "Done."
Write-Host "  App: $exe"
Write-Host "  Zip: $zip"
Write-Host "  Size: $size"
Write-Host ""
Write-Host "Remember: users still need Ghostscript for CMYK conversion, EPS"
Write-Host "validation and previews. See README for install instructions."
