# Brightwheel Media Downloader

Bulk-download high-resolution photos and HLS videos from your child's Brightwheel feed, organized cleanly by year with proper **EXIF/MP4 timestamps, teacher captions, and optional GPS coordinates** so Google Photos and Apple Photos sort every memory chronologically.

Designed for both:
- **Yearly archiving** — back up an entire school year in one go.
- **Regular incremental backups** — export just the newest photos & videos every week or month and sync them to your local drive or Google Photos without duplicates.

## How It Works

1. **Browser Userscript (`scraper/brightwheel-scraper.user.js`)** — Runs inside your logged-in Brightwheel tab, auto-scrolls the feed, clicks **Load More**, and exports a single `brightwheel_manifest_*.json` file to your browser's **Downloads** folder (no `GM_download` permission or whitelist headaches).
2. **Media Processor (`brightwheel-dl` binary or `process_media.py`)** — Concurrently downloads photos and remuxes CloudFront-signed `.m3u8` HLS videos into `.mp4` files using `ffmpeg`, stamping dates, timezone offsets, teacher captions, and optional daycare GPS coordinates.

### Key Features

- **Yearly & incremental modes:** Choose **Full / Yearly Feed** or **Since Date (regular backup)** in the browser panel—the script remembers each child's last export date and automatically stops scrolling once it passes that date.
- **Idempotent re-runs & automatic year sorting:** Filenames include a deterministic hash of each media URL path (`YYYY-MM-DD_HHMM_<id>.<ext>`), and files are sorted into `photos/<year>/` and `videos/<year>/` using each item's own post date (even across Dec → Jan incremental runs).
- **Easy Google Photos upload (`--stage-new`):** Optionally collect *only* the newly downloaded photos and videos from the current run into `to_upload/<YYYY-MM-DD>/` so you can drag just the fresh batch into Google Photos.
- **One-line repeat runs (`--config`):** Save your output folder, daycare GPS, timezone, and staging preference once in `config.json`, then point directly at your `Downloads` folder to automatically pick the newest manifest.
- **No Python required (optional):** Prebuilt standalone binaries for Windows, macOS, and Linux are built automatically on every GitHub Release.
- **Crash-safe & full HLS support:** Atomic `.tmp` writes prevent corrupt files; HLS downloader handles CloudFront-signed media playlists, multi-variant master playlists, and `#EXT-X-KEY` / `#EXT-X-MAP` URIs losslessly (`-c copy`).

---

## Step 1: Install the Browser Userscript (All Platforms)

1. Install [Tampermonkey](https://www.tampermonkey.net/) or [Violentmonkey](https://violentmonkey.github.io/) in Chrome, Firefox, Edge, or Safari.
2. Open the extension Dashboard → **+** (Create a new script) → paste the contents of `scraper/brightwheel-scraper.user.js` → **Save**.

## Step 2: Choose How to Run the Downloader

### Option A: Standalone Binary (Recommended — No Python Required)

Download the latest binary for your OS from the **[Releases](https://github.com/your-username/brightwheel-feed-scrapper/releases)** page:
- **Windows:** `brightwheel-dl-windows-x64.exe`
- **macOS (Apple Silicon):** `brightwheel-dl-macos-arm64`
- **Linux (x64):** `brightwheel-dl-linux-x64`

Photos work immediately with zero other installs. To download **videos**, install **FFmpeg** once:
- **Windows (PowerShell):** `winget install Gyan.FFmpeg` *(then open a new PowerShell window, or drop `ffmpeg.exe` in the same folder as `brightwheel-dl-windows-x64.exe`)*
- **macOS:** `brew install ffmpeg`
- **Ubuntu / Debian / WSL:** `sudo apt install ffmpeg`

> **macOS first-run tip:** If macOS blocks the unsigned binary, allow it once with:
> ```bash
> chmod +x ~/Downloads/brightwheel-dl-macos-arm64
> xattr -d com.apple.quarantine ~/Downloads/brightwheel-dl-macos-arm64
> ```

### Option B: Run from Source (Python 3.9+)

Install **Python 3.9+** and **FFmpeg**, then clone and install dependencies:

#### Windows (PowerShell)
```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
git clone https://github.com/your-username/brightwheel-feed-scrapper.git
cd brightwheel-feed-scrapper
py -m pip install -r requirements.txt
```

#### Windows (WSL / Ubuntu)
```bash
sudo apt update && sudo apt install -y python3 python3-pip ffmpeg
git clone https://github.com/your-username/brightwheel-feed-scrapper.git
cd brightwheel-feed-scrapper
python3 -m pip install -r requirements.txt
```

#### macOS
```bash
brew install python ffmpeg
git clone https://github.com/your-username/brightwheel-feed-scrapper.git
cd brightwheel-feed-scrapper
python3 -m pip install -r requirements.txt
```

#### Linux (Ubuntu / Debian)
```bash
sudo apt update && sudo apt install -y python3 python3-pip ffmpeg
git clone https://github.com/your-username/brightwheel-feed-scrapper.git
cd brightwheel-feed-scrapper
python3 -m pip install -r requirements.txt
```

---

## Usage

### 1. Export a Manifest from Brightwheel

1. Open your child's Brightwheel activity feed at `https://schools.mybrightwheel.com/`.
2. Refresh the page (`Ctrl+F5` / `Cmd+Shift+R`) so **⬇️ Export Media Manifest** appears in the bottom-right corner.
3. Click **⬇️ Export Media Manifest** and choose a mode:
   - **Full / Yearly Feed** — *(Tip: filter Brightwheel by one year first to keep browser memory low and finish before signed URLs expire.)* Enter the year (e.g., `2026`) and click **Start Export**.
   - **Since Date (regular backup)** — Automatically pre-filled with the newest date from your previous export on this child's feed. Stops scrolling automatically once the feed passes that date.
4. Keep the tab active while it scrolls and clicks **Load More**. When finished, your browser downloads `brightwheel_manifest_<label>.json` into your **Downloads** folder. *(Click the red **⏹️ Stop & Export** button anytime to stop early.)*

### 2. Download & Stamp Metadata

Run the downloader soon after exporting (Brightwheel's CloudFront signed URLs typically expire after a few hours). Passing your **Downloads** folder automatically selects the newest `brightwheel_manifest_*.json`:

#### Windows (PowerShell)
```powershell
# Using standalone binary:
.\brightwheel-dl-windows-x64.exe "$env:USERPROFILE\Downloads" --out-dir "$env:USERPROFILE\Pictures\Brightwheel"

# Or using Python source:
py process_media.py "$env:USERPROFILE\Downloads" --out-dir "$env:USERPROFILE\Pictures\Brightwheel"
```

#### Windows (WSL)
```bash
python3 process_media.py /mnt/c/Users/<YourWindowsUsername>/Downloads --out-dir /mnt/c/Users/<YourWindowsUsername>/Pictures/Brightwheel
```

#### macOS / Linux
```bash
# Using standalone binary (macOS example):
./brightwheel-dl-macos-arm64 ~/Downloads --out-dir ~/Pictures/Brightwheel

# Or using Python source:
python3 process_media.py ~/Downloads --out-dir ~/Pictures/Brightwheel
```

Optional — pin photos and videos to your daycare's location on the Google Photos / Apple Photos map by adding `--lat` and `--lon`:
```bash
python3 process_media.py ~/Downloads --out-dir ~/Pictures/Brightwheel --lat 37.2560 --lon -121.9230
```

### 3. Regular Backups → Local Archive & Google Photos

For effortless weekly or monthly runs, copy `config.example.json` to `config.json` once and set your archive path, optional daycare GPS, and `"stage_new": true`:

```bash
cp config.example.json config.json
```

*(Note: `config.json` is listed in `.gitignore` so personal paths and daycare coordinates are never committed.)*

Then every regular backup is a single command:
- **macOS / Linux:** `python3 process_media.py --config config.json ~/Downloads`
- **Windows (PowerShell):** `py process_media.py --config config.json "$env:USERPROFILE\Downloads"` *(or `.\brightwheel-dl-windows-x64.exe --config config.json "$env:USERPROFILE\Downloads"`)*

**Getting new memories into Google Photos:**
- **Option 1 — Fast drag-and-drop (great for shared family albums):** With `"stage_new": true` (or `--stage-new`), every newly downloaded photo and video from this run is also linked into `<out-dir>/to_upload/<YYYY-MM-DD>/`. Drag that single folder into [photos.google.com](https://photos.google.com), upload, and delete `to_upload/<YYYY-MM-DD>/` afterward—your master archive in `photos/` and `videos/` stays intact.
- **Option 2 — Hands-off automatic sync:** Point **Google Drive for Desktop** (set to back up to Google Photos) — or self-hosted **Immich** / **iCloud Drive** — at your `photos/` and `videos/` folders. Every time you run the downloader, only newly downloaded files sync automatically.

---

### CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `manifests` | *(required)* | One or more `brightwheel_manifest_*.json` files, or a directory (e.g. `~/Downloads`) to auto-select the newest manifest |
| `--config PATH` | `None` | JSON config file for default options (CLI flags override config values) |
| `--out-dir DIR` | Current directory | Base archive directory |
| `--lat FLOAT` | `None` | Daycare latitude (`-90` to `90`); must be paired with `--lon` |
| `--lon FLOAT` | `None` | Daycare longitude (`-180` to `180`); must be paired with `--lat` |
| `--timezone TZ` | System local TZ | IANA timezone for post timestamps (e.g., `America/Los_Angeles`) |
| `--workers N` | `4` | Number of concurrent downloads |
| `--retries N` | `3` | Retry attempts for transient network errors |
| `--timeout SEC` | `30` | HTTP request timeout in seconds |
| `--skip-photos` | `False` | Download videos only |
| `--skip-videos` | `False` | Download photos only |
| `--stage-new` | `False` | Also link/copy newly downloaded files into `<out-dir>/to_upload/<YYYY-MM-DD>/` |
| `--stage-dir DIR` | `None` | Custom directory for staging newly downloaded files (implies `--stage-new`) |
| `--dry-run` | `False` | Preview files that would be downloaded without writing anything |

## Output Structure

```text
<out-dir>/
├── photos/
│   ├── 2025/
│   │   └── 2025-12-22_1510_9f8e7d6c5b.jpg
│   └── 2026/
│       └── 2026-03-15_1042_a1b2c3d4e5.jpg
├── videos/
│   └── 2026/
│       └── 2026-03-15_1405_1234567890.mp4
└── to_upload/                # Only created when --stage-new / --stage-dir is used
    └── 2026-04-12/
        ├── 2026-03-15_1042_a1b2c3d4e5.jpg
        └── 2026-03-15_1405_1234567890.mp4
```

Re-running the downloader safely skips any photo or video that already exists in your archive.

## Privacy & Security

> **Do not share or commit `brightwheel_manifest_*.json` or `config.json`.**
> Exported manifests contain temporary signed URLs to your child's private photos and videos, along with dates and teacher captions. Both are listed in `.gitignore` by default, and you can safely delete manifest files from `Downloads` once your download finishes.

## Troubleshooting

- **`HTTP 403 (signed URL likely expired)`:** Brightwheel's CloudFront URLs expire after a few hours. Re-export the manifest from the browser and re-run the downloader — already-downloaded files will be skipped automatically.
- **No button appears on Brightwheel:** Make sure Tampermonkey is enabled for `schools.mybrightwheel.com` and do a hard refresh (`Ctrl+F5` / `Cmd+Shift+R`).
- **`'piexif' not installed` note:** Photos still download with accurate file modification timestamps, but EXIF tags inside JPEG files require `pip install -r requirements.txt` (already bundled in the standalone binaries).
- **Brightwheel DOM changes:** Brightwheel occasionally updates CSS class names (`dayLabel`, `activity-card-module-card`). If dates or captions ever fall back to defaults, inspect an activity card in DevTools and open an issue or PR updating the selectors in `scraper/brightwheel-scraper.user.js`.

## Development & Publishing Releases

### Running Tests

No third-party test packages are required—the test suites use Python's built-in `unittest` and Node's built-in test runner:

```bash
python3 -m unittest discover -s tests -v
node --test tests/test_scraper.mjs
```

### Building a GitHub Release

Push a version tag to automatically build and publish standalone binaries for Windows, macOS, and Linux (plus `SHA256SUMS.txt`) via `.github/workflows/release.yml`:

```bash
git tag v1.0.0
git push origin v1.0.0
```

You can also trigger the workflow manually from the GitHub **Actions** tab (**Release Standalone Binaries** → **Run workflow**).

## Disclaimer

This tool is intended strictly for parents and guardians to back up personal photos and videos of their own children from accounts they are authorized to access. It is not affiliated with or endorsed by Brightwheel.

## License

[MIT](LICENSE)
