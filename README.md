# Brightwheel Media Downloader

Bulk-download high-resolution photos and HLS videos from your child's Brightwheel feed, organized cleanly by year with proper **EXIF/MP4 timestamps, teacher captions, and optional GPS coordinates** so Google Photos and Apple Photos sort every memory chronologically.

Designed for both:
- **Yearly archiving** — back up an entire school year in one go.
- **Regular incremental backups** — export just the newest photos & videos every week or month and sync them to your local drive or Google Photos without duplicates.

## How It Works

1. **Browser Userscript (`scraper/brightwheel-scraper.user.js`)** — Runs inside your logged-in Brightwheel tab, auto-scrolls the feed, clicks **Load More**, and exports a single `brightwheel_manifest_*.json` file to your browser's **Downloads** folder (no `GM_download` permission or whitelist headaches).
2. **Python Downloader (`process_media.py`)** — Concurrently downloads photos and remuxes CloudFront-signed `.m3u8` HLS videos into `.mp4` files using `ffmpeg`, stamping dates, timezone offsets, teacher captions, and optional daycare GPS coordinates.

---

## Quick Start (5 Minutes)

### Recommended Naming & Folder Convention

Following one simple convention makes every command below copy-paste ready:
- **Manifest labels in Brightwheel:** `2026_photos` and `2026_videos` *(or just `2026` if exporting together)*
- **Local archive folder:** `Pictures/Brightwheel`

### Step 1: Install the Browser Userscript

1. Install [Tampermonkey](https://www.tampermonkey.net/) or [Violentmonkey](https://violentmonkey.github.io/) in Chrome, Firefox, Edge, or Safari.
2. Open the extension Dashboard → **+** (Create a new script) → paste the contents of `scraper/brightwheel-scraper.user.js` → **Save**.

### Step 2: Clone & One-Time Setup

Install **Python 3.9+** and **FFmpeg** (FFmpeg is only needed for videos), then create a local `.venv` so dependencies stay isolated:

#### macOS
```bash
brew install python ffmpeg
git clone https://github.com/himz/brightwheel-media-downloader.git
cd brightwheel-media-downloader
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

#### Linux / Windows (WSL Ubuntu)
```bash
sudo apt update && sudo apt install -y python3 python3-venv ffmpeg
git clone https://github.com/himz/brightwheel-media-downloader.git
cd brightwheel-media-downloader
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

#### Windows (PowerShell)
```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
git clone https://github.com/himz/brightwheel-media-downloader.git
cd brightwheel-media-downloader
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

> **Tip:** Always run commands with `.venv/bin/python3` (or `.venv\Scripts\python.exe` on Windows) as shown below—that way you never forget `source .venv/bin/activate` in a new terminal and accidentally skip EXIF stamping.

### Step 3: Export from Brightwheel & Download

1. Open your child's Brightwheel feed at `https://schools.mybrightwheel.com/` and filter by **one year** (and optionally **Photo** or **Video** under *Action type* to keep batches clean):

   ![Filter Brightwheel feed by date range and action type](docs/images/01-brightwheel-filter.png)

2. Refresh the page (`Ctrl+F5` / `Cmd+Shift+R`) so **⬇️ Export Media Manifest** appears in the bottom-right corner:

   ![Export Media Manifest button](docs/images/02-export-button.png)

3. Click **⬇️ Export Media Manifest**, leave **Full / Yearly Feed** selected, enter a label like `2026_Photos` (or `2026_Videos` / `2026`), and click **Start Export**:

   ![Brightwheel Media Export popup panel](docs/images/03-export-panel.png)

4. Keep the tab active while it scrolls and clicks **Load More**. When done, it saves `brightwheel_manifest_2026_Photos.json` to your **Downloads** folder. *(Click the red **⏹️ Stop & Export** button anytime to stop early.)*

   ![Active export progress button](docs/images/04-export-progress.png)

5. Run the downloader soon after exporting (Brightwheel's signed URLs expire after a few hours):

#### macOS / Linux
```bash
.venv/bin/python3 process_media.py \
  ~/Downloads/brightwheel_manifest_2026*.json \
  --out-dir ~/Pictures/Brightwheel
```

#### Windows (WSL)
*(Replace `<YourName>` with your Windows username)*
```bash
.venv/bin/python3 process_media.py \
  /mnt/c/Users/<YourName>/Downloads/brightwheel_manifest_2026*.json \
  --out-dir /mnt/c/Users/<YourName>/Pictures/Brightwheel
```

#### Windows (PowerShell)
```powershell
.venv\Scripts\python.exe process_media.py `
  "$env:USERPROFILE\Downloads\brightwheel_manifest_2026*.json" `
  --out-dir "$env:USERPROFILE\Pictures\Brightwheel"
```

- **Optional daycare map pin:** Add `--lat 37.2560 --lon -121.9230` to stamp GPS coordinates for Google Photos / Apple Photos.
- **Additional years:** Swap `2026` for `2025`, `2024`, etc. (or use `brightwheel_manifest_*.json`—already-downloaded files are automatically skipped!).

#### Quick Verify
```bash
# Count downloaded files per year
for d in ~/Pictures/Brightwheel/photos/* ~/Pictures/Brightwheel/videos/*; do
  [ -d "$d" ] && echo "$(ls -1 "$d" | wc -l)  $d"
done
```

---

## Regular Backups (Weekly / Monthly → Local + Google Photos)

1. Copy the sample config once and fill in your archive path, optional daycare GPS, and `"stage_new": true`:
   ```bash
   cp config.example.json config.json
   ```
   *(Note: `config.json` is in `.gitignore` so personal paths and coordinates are never committed.)*
2. Whenever you want to grab new memories, click **⬇️ Export Media Manifest** in Brightwheel, select **Since Date (regular backup)** (automatically pre-filled with the newest date from your previous export on that child's feed), and click **Start Export**. It stops automatically once it passes that date.
3. Run one short command pointing at your `Downloads` folder (it automatically picks the newest `brightwheel_manifest_*.json`):
   - **macOS / Linux:** `.venv/bin/python3 process_media.py --config config.json ~/Downloads`
   - **Windows (WSL):** `.venv/bin/python3 process_media.py --config config.json /mnt/c/Users/<YourName>/Downloads`
   - **Windows (PowerShell):** `.venv\Scripts\python.exe process_media.py --config config.json "$env:USERPROFILE\Downloads"`

### Getting Memories into Google Photos
- **Manual drag-and-drop (great for adding directly to a shared family album):**
  - For a **yearly archive**, drag `photos/<year>/` and `videos/<year>/` straight into [photos.google.com](https://photos.google.com).
  - For **regular backups** with `--stage-new` (or `"stage_new": true` in `config.json`), every *newly downloaded* photo and video from that run is also linked into `<out-dir>/to_upload/<YYYY-MM-DD>/`. Drag that single folder into Google Photos and delete `to_upload/<YYYY-MM-DD>/` afterward—your master archive in `photos/` and `videos/` stays untouched.
- **Hands-off automatic sync:** Point **Google Drive for Desktop** (set to back up to Google Photos) — or self-hosted **Immich** / **iCloud Drive** — at your `photos/` and `videos/` folders.

---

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

Files are named `YYYY-MM-DD_HHMM_<url-hash>.<ext>` and sorted into year folders using each item's own post date (so incremental runs across Dec → Jan stay organized, and re-runs safely skip existing files).

---

## Optional: Standalone Binaries (No Python Required)

Prebuilt executables for Windows (`brightwheel-dl-windows-x64.exe`), macOS (`brightwheel-dl-macos-arm64`), and Linux (`brightwheel-dl-linux-x64`) are published on the **[Releases](https://github.com/himz/brightwheel-media-downloader/releases)** page with `piexif` bundled (you only need FFmpeg for videos). Replace `.venv/bin/python3 process_media.py` in any command above with the binary path:

- **Windows (PowerShell):**
  ```powershell
  .\brightwheel-dl-windows-x64.exe "$env:USERPROFILE\Downloads\brightwheel_manifest_2026*.json" --out-dir "$env:USERPROFILE\Pictures\Brightwheel"
  ```
- **Linux / WSL:**
  ```bash
  chmod +x ./brightwheel-dl-linux-x64
  ./brightwheel-dl-linux-x64 ~/Downloads/brightwheel_manifest_2026*.json --out-dir ~/Pictures/Brightwheel
  ```
- **macOS (Apple Silicon):**
  ```bash
  chmod +x ./brightwheel-dl-macos-arm64
  xattr -d com.apple.quarantine ./brightwheel-dl-macos-arm64   # first run only, if macOS blocks the unsigned binary
  ./brightwheel-dl-macos-arm64 ~/Downloads/brightwheel_manifest_2026*.json --out-dir ~/Pictures/Brightwheel
  ```

---

## CLI Options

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

---

## FAQ & Troubleshooting

### Typed characters stopped showing up in my terminal after pressing `Ctrl+C`
If `ffmpeg` gets interrupted mid-download, it can occasionally leave terminal echo turned off so your typing looks invisible. Type this (even though you won't see the letters) and press **Enter**:
```bash
stty sane
```
If your terminal still looks garbled, type `reset` and press **Enter**. *(Recent versions pass `-nostdin` to `ffmpeg` to prevent this automatically.)*

### `[note] 'piexif' not installed — photos will skip EXIF stamping`
You ran system `python3` instead of the virtual environment where `piexif` was installed. Run with `.venv/bin/python3 process_media.py ...` (or `.venv\Scripts\python.exe` on Windows). If photos were already downloaded without EXIF during that run, delete that year's `photos/<year>/` folder and re-run with `.venv/bin/python3` so they get re-downloaded with full EXIF dates and captions.

### `error: externally-managed-environment` when running `pip install`
Ubuntu 24.04, Debian, and Homebrew macOS block global `pip install`. Use the `.venv` setup commands in **Step 2** above.

### `HTTP 403 (signed URL likely expired)`
Brightwheel's CloudFront media URLs expire after a few hours. Re-export the manifest from Brightwheel and re-run `process_media.py` — every file already downloaded will be skipped automatically.

### I previously uploaded Brightwheel photos to Google Photos without proper dates—should I delete them first?
**Yes.** Because the newly downloaded files have EXIF/MP4 timestamps and captions embedded, their file hashes differ from the old unstamped files—uploading without deleting first creates duplicates. You can easily find and select your old upload batch at Google Photos' **Recently Added** view (`https://photos.google.com/search/_tra_`), move them to Trash (60-day safety net), and then upload your newly stamped folders.

### I exported separate photo and video manifests—why did passing `~/Downloads` only process one?
Passing a directory automatically picks only the **single newest** `brightwheel_manifest_*.json` file. When you export multiple manifests (e.g., `2026_photos` and `2026_videos`), pass a wildcard (`~/Downloads/brightwheel_manifest_2026*.json`) or list both file paths.

### What is the `to_upload/` folder for?
It is only created when you pass `--stage-new` (or set `"stage_new": true` in `config.json`). It holds only the newly downloaded files from that run so you can drag just the new batch into Google Photos and delete `to_upload/<date>/` afterward without affecting `photos/` or `videos/`.

### No export button appears on Brightwheel / dates or captions look wrong
Make sure Tampermonkey is enabled for `schools.mybrightwheel.com` and do a hard refresh (`Ctrl+F5` / `Cmd+Shift+R`). Brightwheel occasionally updates CSS class names (`dayLabel`, `activity-card-module-card`); if dates or captions ever fall back to defaults, inspect an activity card in DevTools and open an issue or PR updating the selectors in `scraper/brightwheel-scraper.user.js`.

---

## Privacy & Security

> **Do not share or commit `brightwheel_manifest_*.json` or `config.json`.**
> Exported manifests contain temporary signed URLs to your child's private photos and videos, along with dates and teacher captions. Both are listed in `.gitignore` by default, and you can safely delete manifest files from `Downloads` once your download finishes.

## Development & Publishing Releases

```bash
# Run unit tests (no third-party test packages required)
python3 -m unittest discover -s tests -v
node --test tests/test_scraper.mjs

# Publish a new release with standalone binaries
git tag v1.0.0
git push origin v1.0.0
```

## Disclaimer

This tool is intended strictly for parents and guardians to back up personal photos and videos of their own children from accounts they are authorized to access. It is not affiliated with or endorsed by Brightwheel.

## License

[MIT](LICENSE)
