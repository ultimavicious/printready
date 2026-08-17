# PrintReady

Turn a raster image into a print-ready, high-DPI `.eps` file sized for
large-format output — banners, signs, vehicle wraps, trade-show graphics.

Two ways to get there, chosen per image:

- **AI Upscale** — Real-ESRGAN super-resolution for photographs and AI-generated
  art, embedded into an EPS at the exact physical size and DPI you ask for.
- **Vector Trace** — vtracer or potrace converts logos, line art and flat-colour
  graphics into *true vector paths*. The result has no resolution at all: it is
  as sharp on a 40-foot wall as on a business card.

Ships as a desktop app (PySide6), a CLI, and an importable Python library.

---

## Table of contents

- [Install](#install)
- [Platform support](#platform-support)
- [External dependencies](#external-dependencies)
- [Using the app](#using-the-app)
- [Using the CLI](#using-the-cli)
- [Using it as a library](#using-it-as-a-library)
- [Choosing a mode](#choosing-a-mode)
- [Choosing a DPI](#choosing-a-dpi)
- [About the EPS output](#about-the-eps-output)
- [CMYK](#cmyk)
- [Building a standalone app](#building-a-standalone-app)
- [Tests](#tests)
- [Project layout](#project-layout)
- [Troubleshooting](#troubleshooting)

---

## Install

Requires **Python 3.10+**.

```bash
git clone <your-repo> printready && cd printready
python3 -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[all]"
python -m build_tools.fetch_vendor                      # downloads Real-ESRGAN (~52 MB)
printready doctor                                     # confirm everything is wired up
```

`printready doctor` prints exactly what was found and what each missing piece
would have enabled. Nothing it lists is mandatory — the app degrades feature by
feature rather than failing outright.

---

## Platform support

| | macOS | Windows | Linux |
|---|---|---|---|
| Engine, CLI, GUI | verified | written for it, **verified by CI** once pushed | should work, untested |
| Real-ESRGAN | verified (Metal, native arm64) | needs a Vulkan-capable GPU driver | needs Vulkan |
| Ghostscript / potrace | verified | detected as `gswin64c.exe` etc. | detected |
| PyInstaller build | verified end to end | via GitHub Actions, see below | not attempted |

**Everything in this repo was developed and tested on macOS (Apple Silicon).**
The Windows paths are written deliberately rather than assumed, and are covered
by `tests/test_windows.py`, which simulates the platform to lock down the
decisions that are invisible from macOS: the `gswin64c.exe` binary name and its
fallbacks, `.exe` suffixing, per-OS install instructions, which release asset is
fetched, and LF line endings in the EPS output.

Simulating a platform is not the same as running on one — which is why
[the included CI workflow](#build-via-github-actions-no-windows-machine-required)
builds on a real Windows runner and then *runs the packaged executable* through
a full conversion. Push the repo to GitHub and the first green build is your
proof; until then, treat Windows as "should work, please report what breaks".

Windows-specific things worth knowing:

- **Two executables.** The build produces `PrintReady.exe` (windowed) *and*
  `printready-cli.exe` (console). Windows GUI-subsystem binaries have no stdout
  at all, so `PrintReady.exe doctor` would print nothing — use
  `printready-cli.exe` for anything on the command line. macOS needs no
  equivalent.
- **Ghostscript is named differently.** PrintReady looks for `gswin64c`, then
  `gswin32c`, then `gs`. If the installer did not add it to `PATH`, set
  `PRINTREADY_GS` to the full path.
- **Vulkan.** `realesrgan-ncnn-vulkan` needs a Vulkan-capable GPU driver. Modern
  Intel/AMD/NVIDIA drivers include one; if it is missing, PrintReady falls back
  to Lanczos and says so rather than failing.
- **Blocked downloads.** Windows may flag the fetched Real-ESRGAN binary.
  Right-click → Properties → Unblock, or re-fetch with
  `python -m build_tools.fetch_vendor`.

If you hit something on Windows, `printready-cli.exe doctor` is the first thing
to run — it reports exactly what was found and where.

---

## External dependencies

| Tool | Required? | What it gives you | If missing |
|---|---|---|---|
| **Ghostscript** | Recommended | CMYK conversion, EPS validation, on-screen previews | EPS is still written; validation and preview are skipped |
| **Real-ESRGAN** | Bundled | AI super-resolution | Falls back to Lanczos resampling |
| **vtracer** | pip install | Colour vector tracing | Vector mode falls back to potrace (B&W only) |
| **potrace** | Optional | Black-and-white tracing fallback | vtracer covers this case anyway |

### Installing Ghostscript

**macOS**
```bash
brew install ghostscript
```

**Windows** — download the 64-bit AGPL release from
<https://ghostscript.com/releases/gsdnld.html>. Either add its `bin` folder to
`PATH`, or point PrintReady straight at it:
```
setx PRINTREADY_GS "C:\Program Files\gs\gs10.07.1\bin\gswin64c.exe"
```

**Linux**
```bash
sudo apt install ghostscript      # Debian / Ubuntu
sudo dnf install ghostscript      # Fedora
```

PrintReady also honours `PRINTREADY_POTRACE` and `PRINTREADY_REALESRGAN` if you
keep those binaries somewhere unusual.

### Why Ghostscript is not bundled

Ghostscript is AGPL-licensed. Redistributing it inside a closed-source
application triggers the AGPL's source-disclosure obligations, so PrintReady
detects a user-installed copy instead of shipping one. This is also why the
raster EPS writer does not depend on it — see
[About the EPS output](#about-the-eps-output).

---

## Using the app

```bash
printready gui          # or: python -m printready
```

1. **Drop an image** on the panel (or click to browse; drop a *folder* for batch
   mode).
2. **Set the print size and DPI.** The box underneath tells you the pixel
   dimensions required, the DPI your source currently provides, and the upscale
   factor needed to close the gap. Presets cover common banner and sign sizes.
3. **Pick a mode** — *AI Upscale* or *Vector Trace* — and tune it.
4. **Press Preview.** This processes a centre crop at full quality, so what you
   see is genuine per-pixel output rather than a shrunken approximation. It
   returns in seconds instead of minutes.
5. **Export EPS.** After export, the right-hand pane re-renders the finished EPS
   through Ghostscript, so you are looking at the actual file, not a prediction.

**Batch mode**: drop a folder, or *File → Open Folder*. One settings panel
applies to every image. By default each image keeps its own aspect ratio
(anchored on your width), so a folder mixing portrait and landscape does not get
stretched. One corrupt file does not abort the run — you get a per-file report at
the end.

---

## Using the CLI

```bash
# A photo onto a 8ft x 4ft banner
printready convert photo.jpg -o banner.eps --size 96x48in --dpi 150

# A logo as true vectors — resolution independent
printready convert logo.png -o logo.eps --size 24x24in --mode vector --colors 8

# Metric, close-viewing signage, colour-managed CMYK
printready convert art.png -o sign.eps --size 250x120cm --dpi 300 \
    --color cmyk --cmyk-profile ~/profiles/FOGRA39.icc

# A whole folder
printready batch ./artwork -o ./eps --size 48x24in --dpi 150

# Inspect and validate an existing EPS
printready inspect banner.eps

# What's installed?
printready doctor
```

`--size` accepts `96x48in`, `100x50cm`, `250x120mm`, `24×36`, or a bare
`96x48` (inches assumed).

Useful flags:

| Flag | Purpose |
|---|---|
| `--mode upscale\|vector` | processing mode |
| `--model general\|anime\|illustration` | Real-ESRGAN variant |
| `--upscaler auto\|realesrgan\|lanczos` | force a backend |
| `--color rgb\|cmyk\|gray` | output colour space |
| `--cmyk-profile FILE.icc` | colour-managed separation |
| `--encoding flate\|dct` | lossless (default) or JPEG-compressed |
| `--colors / --detail / --smoothing` | vector tuning |
| `--engine vtracer\|potrace` | tracing engine |
| `--stretch` | batch: force exact size instead of preserving aspect |
| `--no-validate` | skip the Ghostscript check |

Exit codes: `0` success, `1` job failure, `2` bad usage, `130` interrupted.

---

## Using it as a library

The engine has no GUI imports anywhere, so it works fine in a script or server.

```python
from printready.spec import PrintSpec
from printready.pipeline import JobSettings, process_image

spec = PrintSpec(width=96, height=48, dpi=150, unit="in")
print(spec.describe())          # 96 x 48 in @ 150 DPI = 14,400 x 7,200 px
print(spec.target_px)           # (14400, 7200)

result = process_image(
    "photo.jpg",
    "banner.eps",
    JobSettings(spec=spec, mode="upscale", color_mode="rgb"),
    progress=lambda fraction, message: print(f"{fraction:.0%} {message}"),
)
print(result.summary())
```

Everything that can fail because of user input or machine configuration raises a
`PrintReadyError` carrying both a `.message` and an actionable `.remedy`.

---

## Choosing a mode

| Your image | Mode | Why |
|---|---|---|
| Photograph | **AI Upscale** | Continuous tone; tracing would posterise it into mush |
| AI-generated art | **AI Upscale** | Usually 1024², needs real enlargement |
| Logo, wordmark | **Vector Trace** | Flat colour, hard edges — becomes infinitely scalable |
| Line art, icons | **Vector Trace** | Same |
| Screenshot with text | **Vector Trace** | Keeps type crisp at any size |
| Textured illustration | **AI Upscale** | Too much colour variation to trace cleanly |

Not sure? Press **Preview** — it renders both cheaply.

---

## Choosing a DPI

DPI is a function of **viewing distance**, not of ambition. More pixels than the
eye can resolve at the viewing distance is wasted file size and wasted RIP time.

| Piece | Viewing distance | DPI |
|---|---|---|
| Vehicle wrap, building banner | 10 ft+ | 72–100 |
| Trade-show backdrop | 6–10 ft | 100–120 |
| Retractable banner, large sign | 3–6 ft | 150 |
| Yard sign, poster | 1–3 ft | 200–300 |
| Handheld print | < 1 ft | 300 |

The default of 150 suits most large-format work. PrintReady refuses jobs above
500 megapixels with an explanation rather than exhausting your RAM.

---

## About the EPS output

PrintReady writes the EPS container itself rather than shelling out to
Ghostscript or ImageMagick. That is a deliberate choice:

- Ghostscript is a PostScript *interpreter*. Getting an EPS out of it means
  going image → PDF → `eps2write`, which **re-encodes the image** and takes
  bounding-box and resolution control away from you.
- Writing the container directly means the `%%BoundingBox`, `%%HiResBoundingBox`
  and physical size are exactly what you asked for, to six decimal places.
- It removes a hard dependency on an AGPL binary.

What you get:

- **DSC-conformant, PostScript Language Level 2** — understood by every RIP and
  every version of Illustrator since 1991.
- **ASCII85 + Flate** encoding: lossless and 7-bit clean, so the file survives
  email, text-mode FTP and print queues that mangle binary. `--encoding dct`
  swaps in baseline JPEG when file size matters more than fidelity.
- **Exact physical sizing.** A 96×48in job produces `%%BoundingBox: 0 0 6912
  3456` — 96×72 and 48×72 points.
- **Streaming writer.** Pixel data is compressed and encoded incrementally, so
  peak memory stays near one horizontal band rather than three copies of the
  image.
- **Vector output is genuinely vector.** vtracer's SVG is translated directly
  into PostScript `moveto`/`lineto`/`curveto`/`fill` operators, with per-path
  affine transforms preserved. Nothing is rasterised anywhere in that path.

Every export is validated by parsing it back through Ghostscript, and the result
is reported honestly in the summary (`validated: yes/no`).

---

## CMYK

Most print shops want CMYK — but converting RGB → CMYK *correctly* requires an
ICC profile describing the press and the stock. There is no single right answer,
so PrintReady gives you two honest options instead of one dishonest one:

1. **Colour-managed** (recommended): pass `--cmyk-profile` (or choose one in the
   GUI) with the ICC profile your print shop supplies. Conversion runs through
   Little CMS with a selectable rendering intent.
2. **Naive**: the textbook `C = 1 − R` formula with grey-component replacement.
   Fast, profile-free, **not colour managed** — and PrintReady says so, loudly,
   in the warnings.

The safest default is still **RGB**: a modern RIP will separate with the press's
own profile better than any guess made here. Ask your print shop what they want
before reaching for CMYK.

Vector output is always written in RGB — spot colours and overprint are decisions
best made in Illustrator or at the RIP.

---

## Building a standalone app

### PyInstaller cannot cross-compile

A Windows `.exe` must be built **on Windows**, and a macOS `.app` **on macOS**.
PyInstaller freezes the host's own Python runtime and native libraries into the
bundle; there is no target flag that changes this. So there are exactly three
ways to get a Windows executable:

| Route | Needs a Windows machine? | Notes |
|---|---|---|
| **GitHub Actions** (included) | No | Recommended. Builds both platforms on every push. |
| Local Windows build | Yes | `build_tools\build_windows.ps1` |
| Wine on macOS/Linux | No | Not supported — unreliable bundles, and effectively a non-starter on Apple Silicon |

### Build via GitHub Actions (no Windows machine required)

`.github/workflows/build.yml` builds Windows and macOS in parallel on GitHub's
runners. Push the repo to GitHub and it runs automatically; or trigger it from
the **Actions** tab with **Run workflow**.

```bash
git remote add origin https://github.com/<you>/printready.git
git push -u origin main
```

Then **Actions → Build → PrintReady-windows-x64 → Download**. You get a zip
containing `PrintReady.exe` and `printready-cli.exe`.

To cut a versioned release with both platforms attached:

```bash
git tag v1.0.0 && git push --tags
```

The workflow does more than compile — it installs Ghostscript, runs the test
suite, then **runs the packaged executable**: `doctor`, a raster conversion, a
vector trace, and an `inspect` validation, failing the build if any of them
misbehave or produce a suspiciously small file. So a green Windows build is
evidence the `.exe` actually works, not just that it linked.

The Real-ESRGAN tests are deselected on CI (`-m "not slow"`) because runners
have no Vulkan-capable GPU.

### Build locally

```bash
# macOS  ->  dist/PrintReady.app + a .dmg
./build_tools/build_macos.sh

# Windows  ->  dist\PrintReady\{PrintReady.exe, printready-cli.exe} + a .zip
powershell -ExecutionPolicy Bypass -File build_tools\build_windows.ps1
```

The Windows build produces **two** binaries from the same entry point:
`PrintReady.exe` (windowed, for the GUI) and `printready-cli.exe`
(console-subsystem, for scripting). See
[Platform support](#platform-support) for why.

Both scripts install build dependencies, fetch the Real-ESRGAN binary, run the
test suite, build with PyInstaller, and smoke-test the bundle by running
`doctor` inside it.

**What is bundled**: Python, PySide6, Pillow, NumPy, vtracer, and the
Real-ESRGAN binary with its models (~170 MB total).

**What is not bundled**: **Ghostscript** — AGPL, see
[above](#why-ghostscript-is-not-bundled). The app detects it at startup and
shows per-OS install instructions if it is absent, rather than failing silently.
`potrace` is likewise optional and not bundled.

Notes:

- The macOS build is **ad-hoc signed** so it runs on the build machine. To
  distribute it, sign with a Developer ID and notarise — the command is in a
  comment in `build_macos.sh`.
- On Windows the Real-ESRGAN binary needs a Vulkan-capable GPU driver. Without
  one the app falls back to Lanczos and says so.

---

## Tests

```bash
pytest                    # ~160 tests, about a second
pytest -m "not slow"      # skip the Real-ESRGAN integration test
pytest --cov=printready   # coverage
```

The suite covers the print-size arithmetic, the EPS container (including a
byte-exact ASCII85 + Flate round trip and a check that data survives band
boundaries), SVG path translation, affine transforms, colour conversion, image
loading and its failure modes, batch behaviour, and the CLI.

Where Ghostscript is available it goes further and **renders the generated EPS
back to pixels**, then asserts that corner markers land in the right corners —
which is what actually catches y-axis flips and misplaced transforms. Tests
needing Ghostscript or vtracer skip cleanly when those are absent.

Fixtures are generated in `tests/conftest.py`, so there are no binary blobs in
the repo.

---

## Project layout

```
printready/
    spec.py         physical size / DPI -> pixel arithmetic
    imageio.py      loading, validation, mode normalisation
    eps.py          EPS writers + SVG path -> PostScript translation
    upscale.py      Real-ESRGAN and Lanczos backends, pass planning
    vectorize.py    vtracer / potrace tracing, SVG parsing
    color.py        CMYK conversion (ICC and naive)
    pipeline.py     orchestration: the engine's public API
    tools.py        external binary discovery + install instructions
    errors.py       error types, each carrying a remedy
    cli.py          command line interface
    gui/            PySide6 layer (imports the engine; engine never imports it)
tests/              pytest suite with generated fixtures
build_tools/        PyInstaller spec, build scripts, vendor fetcher
```

The GUI depends on the engine and never the reverse, so the whole pipeline is
testable headless.

---

## Troubleshooting

**"Ghostscript is not installed"** — see
[External dependencies](#external-dependencies). Export still works; you lose
validation, previews and CMYK.

**"Real-ESRGAN binary not found"** — run `python -m build_tools.fetch_vendor`.
Until then, upscaling uses Lanczos, which is still fine for enlargements up to
about 2×.

**macOS: "cannot be opened because the developer cannot be verified"** —
```bash
xattr -dr com.apple.quarantine /Applications/PrintReady.app
```

**Real-ESRGAN fails with a GPU or Vulkan error** — update your graphics driver,
or switch the engine to Lanczos. The ncnn binary needs a Vulkan-capable GPU
(Metal via MoltenVK on macOS).

**"Requested output exceeds the safety limit"** — you are asking for more than
500 MP. Lower the DPI; at large-format viewing distances the extra pixels are
invisible anyway. See [Choosing a DPI](#choosing-a-dpi).

**Vector trace produced no paths / looks wrong** — Vector mode is for flat
artwork. On a photograph it will fail or produce nonsense; use AI Upscale. If a
logo traces poorly, raise **Detail** and lower **Corner smoothing**.

**Traced edges look too rounded** — lower **Corner smoothing**. At 50 it matches
vtracer's own default; sharp geometric logos usually want 20–30.

**The EPS opens but looks empty in Preview.app** — recent macOS versions dropped
EPS rendering. Check it with `printready inspect file.eps`, or open it in
Illustrator, Inkscape, or Ghostscript (`gs file.eps`).

---

## Licence

MIT for PrintReady itself. Bundled and detected components keep their own
licences: Real-ESRGAN (BSD-3-Clause), ncnn (BSD-3-Clause), vtracer (MIT),
potrace (GPL-2.0), Ghostscript (AGPL-3.0, detected — never redistributed).
