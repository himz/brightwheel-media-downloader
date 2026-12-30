#!/usr/bin/env python3
"""Download and metadata-stamp Brightwheel photos and HLS videos from exported manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence
from zoneinfo import ZoneInfo

try:
    import piexif

    HAS_PIEXIF = True
except ImportError:
    HAS_PIEXIF = False

HEADERS = {"User-Agent": "Mozilla/5.0"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^\d{2}:\d{2}$")
URI_ATTR_RE = re.compile(r'URI="([^"]+)"')
BANDWIDTH_RE = re.compile(r"BANDWIDTH=(\d+)")

KNOWN_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif")
CONTENT_TYPE_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heic",
}

# Standard EXIF tags for timezone offsets (EXIF 2.31)
EXIF_OFFSET_TIME = 36880
EXIF_OFFSET_TIME_ORIGINAL = 36881
EXIF_OFFSET_TIME_DIGITIZED = 36882

ALLOWED_CONFIG_KEYS = {
    "out_dir",
    "lat",
    "lon",
    "timezone",
    "workers",
    "retries",
    "timeout",
    "skip_photos",
    "skip_videos",
    "stage_new",
    "stage_dir",
}

_PRINT_LOCK = threading.Lock()


class DownloadError(RuntimeError):
    """Raised when downloading or processing a media item fails."""


@dataclass(frozen=True)
class MediaItem:
    media_type: str
    date: str
    time: str
    caption: str
    url: str
    year: str


@dataclass(frozen=True)
class ProcessResult:
    item: MediaItem
    status: str  # "ok", "skip", "dry-run", "fail"
    path: Optional[Path] = None
    staged_path: Optional[Path] = None
    error: Optional[str] = None


def log(message: str) -> None:
    with _PRINT_LOCK:
        print(message, flush=True)


def sanitize_segment(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(value or "").strip())
    return cleaned or fallback


def resolve_item_year(date_str: str, fallback_year: str) -> str:
    """Prefer the item's actual YYYY from its date so cross-year incremental runs sort cleanly."""
    if DATE_RE.match(date_str):
        return date_str[:4]
    return sanitize_segment(fallback_year, "Unknown_Year")


def derive_media_id(url: str, length: int = 10) -> str:
    """Return a deterministic short hash derived from the URL path (ignoring expiring query params)."""
    parsed = urllib.parse.urlparse(url)
    normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:length]


def build_media_stem(date_str: str, time_str: str, url: str) -> str:
    safe_date = date_str if DATE_RE.match(date_str) else "Unknown-Date"
    safe_time = time_str.replace(":", "") if TIME_RE.match(time_str) else "1200"
    media_id = derive_media_id(url)
    return f"{safe_date}_{safe_time}_{media_id}"


def detect_image_extension(data: bytes, content_type: str = "", url: str = "") -> str:
    """Detect the true image file extension from magic bytes, Content-Type, or URL path."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in (
        b"heic",
        b"heix",
        b"hevc",
        b"mif1",
        b"msf1",
    ):
        return ".heic"

    mime = content_type.split(";", 1)[0].strip().lower()
    if mime in CONTENT_TYPE_TO_EXT:
        return CONTENT_TYPE_TO_EXT[mime]

    url_ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if url_ext in KNOWN_IMAGE_EXTENSIONS:
        return ".jpg" if url_ext == ".jpeg" else url_ext

    return ".jpg"


def find_existing_photo(photo_dir: Path, stem: str, media_id: str) -> Optional[Path]:
    for ext in KNOWN_IMAGE_EXTENSIONS:
        candidate = photo_dir / f"{stem}{ext}"
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate
    if photo_dir.exists():
        for candidate in photo_dir.glob(f"*_{media_id}.*"):
            if candidate.suffix.lower() in KNOWN_IMAGE_EXTENSIONS and candidate.stat().st_size > 0:
                return candidate
    return None


def find_existing_video(video_dir: Path, stem: str, media_id: str) -> Optional[Path]:
    candidate = video_dir / f"{stem}.mp4"
    if candidate.exists() and candidate.stat().st_size > 0:
        return candidate
    if video_dir.exists():
        for match in video_dir.glob(f"*_{media_id}.mp4"):
            if match.stat().st_size > 0:
                return match
    return None


def stage_file_for_upload(src_path: Path, stage_dir: Path) -> Path:
    """Link (or copy as fallback) a newly downloaded file into a staging directory for easy upload."""
    stage_dir.mkdir(parents=True, exist_ok=True)
    dest = stage_dir / src_path.name
    if dest.exists():
        return dest
    try:
        os.link(src_path, dest)
    except OSError:
        shutil.copy2(src_path, dest)
    return dest


def fetch_url(url: str, timeout: int = 30, retries: int = 3) -> tuple[bytes, str]:
    """Fetch URL bytes and Content-Type with retry/backoff for transient network failures."""
    last_exc: Optional[Exception] = None
    attempts = max(1, retries)

    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                content_type = resp.headers.get("Content-Type", "")
                return resp.read(), content_type
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise DownloadError(
                    f"HTTP {e.code} (signed URL likely expired — re-export the manifest from Brightwheel)"
                ) from e
            if e.code == 404:
                raise DownloadError("HTTP 404 (media not found)") from e
            last_exc = e
            if attempt < attempts and (e.code == 429 or e.code >= 500):
                time.sleep(2 ** (attempt - 1))
                continue
            raise DownloadError(f"HTTP {e.code}: {e.reason}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_exc = e
            if attempt < attempts:
                time.sleep(2 ** (attempt - 1))
                continue
            raise DownloadError(str(e)) from e

    raise DownloadError(str(last_exc))


def to_dms_rational(decimal_deg: float) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]]:
    abs_deg = abs(decimal_deg)
    degrees = int(abs_deg)
    minutes_float = (abs_deg - degrees) * 60
    minutes = int(minutes_float)
    seconds = round((minutes_float - minutes) * 60, 4)
    return ((degrees, 1), (minutes, 1), (int(round(seconds * 10000)), 10000))


def format_utc_offset(dt: datetime) -> str:
    raw = dt.strftime("%z")  # e.g. -0800
    if len(raw) == 5:
        return f"{raw[:3]}:{raw[3:]}"
    return "+00:00"


def parse_local_datetime(
    date_str: str,
    time_str: str,
    tz: Optional[ZoneInfo] = None,
) -> Optional[datetime]:
    if not DATE_RE.match(date_str):
        return None
    safe_time = time_str if TIME_RE.match(time_str) else "12:00"
    naive = datetime.strptime(f"{date_str} {safe_time}:00", "%Y-%m-%d %H:%M:%S")
    if tz is not None:
        return naive.replace(tzinfo=tz)
    return naive.astimezone()


def set_file_mtime(filepath: Path, dt: Optional[datetime]) -> None:
    if not dt:
        return
    ts = dt.timestamp()
    os.utime(filepath, (ts, ts))


def _sanitize_exif_dict(exif_dict: dict) -> None:
    """Fix common malformed smartphone EXIF tags that cause piexif.dump() to fail."""
    exif_ifd = exif_dict.get("Exif")
    if isinstance(exif_ifd, dict):
        for tag in (41728, 41729):  # FileSource, SceneType
            val = exif_ifd.get(tag)
            if isinstance(val, int) and 0 <= val <= 255:
                exif_ifd[tag] = bytes([val])


def stamp_jpeg_metadata(
    filepath: Path,
    dt: Optional[datetime],
    caption: str,
    lat: Optional[float],
    lon: Optional[float],
) -> None:
    if not HAS_PIEXIF:
        return

    try:
        try:
            exif_dict = piexif.load(str(filepath))
        except Exception:
            exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}

        _sanitize_exif_dict(exif_dict)

        if dt:
            exif_date = dt.strftime("%Y:%m:%d %H:%M:%S").encode("ascii")
            offset_bytes = format_utc_offset(dt).encode("ascii")
            exif_dict["0th"][piexif.ImageIFD.DateTime] = exif_date
            exif_dict["Exif"][piexif.ExifIFD.DateTimeOriginal] = exif_date
            exif_dict["Exif"][piexif.ExifIFD.DateTimeDigitized] = exif_date
            exif_dict["Exif"][EXIF_OFFSET_TIME] = offset_bytes
            exif_dict["Exif"][EXIF_OFFSET_TIME_ORIGINAL] = offset_bytes
            exif_dict["Exif"][EXIF_OFFSET_TIME_DIGITIZED] = offset_bytes

        if caption:
            exif_dict["0th"][piexif.ImageIFD.ImageDescription] = caption.encode("utf-8")

        if lat is not None and lon is not None:
            exif_dict["GPS"][piexif.GPSIFD.GPSVersionID] = (2, 3, 0, 0)
            exif_dict["GPS"][piexif.GPSIFD.GPSLatitudeRef] = b"N" if lat >= 0 else b"S"
            exif_dict["GPS"][piexif.GPSIFD.GPSLatitude] = to_dms_rational(lat)
            exif_dict["GPS"][piexif.GPSIFD.GPSLongitudeRef] = b"E" if lon >= 0 else b"W"
            exif_dict["GPS"][piexif.GPSIFD.GPSLongitude] = to_dms_rational(lon)

        try:
            exif_bytes = piexif.dump(exif_dict)
        except Exception:
            # Drop potentially corrupt embedded thumbnail / 1st IFD and retry
            exif_dict["1st"] = {}
            exif_dict["thumbnail"] = None
            exif_bytes = piexif.dump(exif_dict)

        piexif.insert(exif_bytes, str(filepath))
    except Exception as e:
        log(f"  [warn] EXIF stamp skipped for {filepath.name}: {e}")


def resolve_signed_uri(uri: str, base_url: str, query: str) -> str:
    """Resolve a relative or absolute HLS URI and preserve CloudFront signed query params."""
    full = urllib.parse.urljoin(base_url, uri)
    if query and "?" not in full:
        return f"{full}{query}"
    return full


def select_best_variant_uri(master_m3u8: str, base_url: str, query: str) -> Optional[str]:
    """If the playlist is an HLS master playlist, return the highest-bandwidth variant URL."""
    lines = master_m3u8.splitlines()
    variants: list[tuple[int, str]] = []

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXT-X-STREAM-INF"):
            bw_match = BANDWIDTH_RE.search(line)
            bandwidth = int(bw_match.group(1)) if bw_match else 0
            j = i + 1
            while j < len(lines):
                candidate = lines[j].strip()
                if candidate and not candidate.startswith("#"):
                    variants.append((bandwidth, resolve_signed_uri(candidate, base_url, query)))
                    i = j
                    break
                j += 1
        i += 1

    if not variants:
        return None
    variants.sort(key=lambda pair: pair[0], reverse=True)
    return variants[0][1]


def patch_m3u8_content(m3u8_text: str, playlist_url: str) -> str:
    """Rewrite segment and tag URIs in a media playlist to absolute signed URLs."""
    parsed = urllib.parse.urlparse(playlist_url)
    path_only = playlist_url.split("?", 1)[0]
    base_url = path_only.rsplit("/", 1)[0] + "/"
    query = f"?{parsed.query}" if parsed.query else ""

    patched_lines: list[str] = []
    for raw_line in m3u8_text.splitlines():
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#"):
            patched_lines.append(resolve_signed_uri(stripped, base_url, query))
        elif stripped.startswith("#") and 'URI="' in stripped:
            patched_lines.append(
                URI_ATTR_RE.sub(
                    lambda m: f'URI="{resolve_signed_uri(m.group(1), base_url, query)}"',
                    raw_line,
                )
            )
        else:
            patched_lines.append(raw_line)

    return "\n".join(patched_lines) + "\n"


def resolve_and_patch_m3u8(url: str, timeout: int = 30, retries: int = 3) -> str:
    """Fetch an HLS playlist, follow master->best variant if needed, and patch all URLs."""
    raw_bytes, _ = fetch_url(url, timeout=timeout, retries=retries)
    playlist_text = raw_bytes.decode("utf-8", errors="replace")

    parsed = urllib.parse.urlparse(url)
    path_only = url.split("?", 1)[0]
    base_url = path_only.rsplit("/", 1)[0] + "/"
    query = f"?{parsed.query}" if parsed.query else ""

    variant_url = select_best_variant_uri(playlist_text, base_url, query)
    if variant_url:
        variant_bytes, _ = fetch_url(variant_url, timeout=timeout, retries=retries)
        playlist_text = variant_bytes.decode("utf-8", errors="replace")
        return patch_m3u8_content(playlist_text, variant_url)

    return patch_m3u8_content(playlist_text, url)


def format_iso6709(lat: float, lon: float) -> str:
    return f"{lat:+08.4f}{lon:+09.4f}/"


def find_ffmpeg() -> Optional[str]:
    """Locate ffmpeg next to a frozen binary or on PATH."""
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / exe_name
            if bundled.is_file():
                return str(bundled)
        beside_exe = Path(sys.executable).resolve().parent / exe_name
        if beside_exe.is_file():
            return str(beside_exe)
    return shutil.which("ffmpeg")


def build_ffmpeg_command(
    m3u8_path: Path,
    out_path: Path,
    dt: Optional[datetime],
    caption: str,
    lat: Optional[float],
    lon: Optional[float],
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file,http,https,tcp,tls,crypto",
        "-allowed_extensions",
        "ALL",
        "-i",
        str(m3u8_path),
        "-c",
        "copy",
        "-movflags",
        "+faststart+use_metadata_tags",
    ]
    if dt:
        utc_iso = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        local_iso = dt.strftime("%Y-%m-%dT%H:%M:%S") + format_utc_offset(dt)
        cmd += [
            "-metadata",
            f"creation_time={utc_iso}",
            "-metadata",
            f"com.apple.quicktime.creationdate={local_iso}",
        ]
    if caption:
        cmd += ["-metadata", f"description={caption}", "-metadata", f"comment={caption}"]
    if lat is not None and lon is not None:
        iso6709 = format_iso6709(lat, lon)
        cmd += [
            "-metadata",
            f"location={iso6709}",
            "-metadata",
            f"com.apple.quicktime.location.ISO6709={iso6709}",
        ]
    cmd.append(str(out_path))
    return cmd


def download_photo(
    item: MediaItem,
    photo_dir: Path,
    dt: Optional[datetime],
    lat: Optional[float],
    lon: Optional[float],
    timeout: int,
    retries: int,
    dry_run: bool,
    stage_dir: Optional[Path] = None,
) -> ProcessResult:
    media_id = derive_media_id(item.url)
    stem = build_media_stem(item.date, item.time, item.url)
    existing = find_existing_photo(photo_dir, stem, media_id)
    if existing:
        return ProcessResult(item=item, status="skip", path=existing)

    if dry_run:
        return ProcessResult(item=item, status="dry-run", path=photo_dir / f"{stem}.jpg")

    data, content_type = fetch_url(item.url, timeout=timeout, retries=retries)
    ext = detect_image_extension(data, content_type=content_type, url=item.url)
    final_path = photo_dir / f"{stem}{ext}"
    tmp_path = photo_dir / f".{stem}{ext}.tmp"

    try:
        tmp_path.write_bytes(data)
        if ext == ".jpg":
            stamp_jpeg_metadata(tmp_path, dt, item.caption, lat, lon)
        set_file_mtime(tmp_path, dt)
        tmp_path.replace(final_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    staged = stage_file_for_upload(final_path, stage_dir) if stage_dir else None
    return ProcessResult(item=item, status="ok", path=final_path, staged_path=staged)


def download_video(
    item: MediaItem,
    video_dir: Path,
    dt: Optional[datetime],
    lat: Optional[float],
    lon: Optional[float],
    timeout: int,
    retries: int,
    dry_run: bool,
    stage_dir: Optional[Path] = None,
    ffmpeg_bin: str = "ffmpeg",
) -> ProcessResult:
    media_id = derive_media_id(item.url)
    stem = build_media_stem(item.date, item.time, item.url)
    existing = find_existing_video(video_dir, stem, media_id)
    if existing:
        return ProcessResult(item=item, status="skip", path=existing)

    final_path = video_dir / f"{stem}.mp4"
    if dry_run:
        return ProcessResult(item=item, status="dry-run", path=final_path)

    patched_m3u8 = resolve_and_patch_m3u8(item.url, timeout=timeout, retries=retries)
    temp_m3u8 = video_dir / f".{stem}.temp.m3u8"
    tmp_mp4 = video_dir / f".{stem}.tmp.mp4"

    try:
        temp_m3u8.write_text(patched_m3u8, encoding="utf-8")
        cmd = build_ffmpeg_command(
            temp_m3u8, tmp_mp4, dt, item.caption, lat, lon, ffmpeg_bin=ffmpeg_bin
        )
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            err_msg = (proc.stderr or "").strip() or f"ffmpeg exited with code {proc.returncode}"
            raise DownloadError(err_msg)
        set_file_mtime(tmp_mp4, dt)
        tmp_mp4.replace(final_path)
    except Exception:
        tmp_mp4.unlink(missing_ok=True)
        raise
    finally:
        temp_m3u8.unlink(missing_ok=True)

    staged = stage_file_for_upload(final_path, stage_dir) if stage_dir else None
    return ProcessResult(item=item, status="ok", path=final_path, staged_path=staged)


def resolve_manifest_inputs(raw_paths: Sequence[Path]) -> list[Path]:
    """Resolve manifest file paths; if a directory is given, select its newest manifest."""
    resolved: list[Path] = []
    for path in raw_paths:
        expanded = path.expanduser()
        if expanded.is_dir():
            candidates = sorted(
                expanded.glob("brightwheel_manifest_*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not candidates:
                raise FileNotFoundError(
                    f"No brightwheel_manifest_*.json files found in directory: {expanded}"
                )
            newest = candidates[0]
            log(f"Selected latest manifest from {expanded}: {newest.name}")
            resolved.append(newest)
        elif expanded.is_file():
            resolved.append(expanded)
        else:
            raise FileNotFoundError(f"Manifest file or directory not found: {expanded}")
    return resolved


def load_manifest_items(manifest_paths: Sequence[Path]) -> list[MediaItem]:
    items: list[MediaItem] = []
    seen_ids: set[str] = set()
    for manifest_path in manifest_paths:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        fallback_year = str(data.get("year", "Unknown_Year"))
        for raw in data.get("items", []):
            url = raw.get("url")
            media_type = raw.get("type")
            if not url or media_type not in ("photo", "video"):
                continue
            media_id = derive_media_id(str(url))
            if media_id in seen_ids:
                continue
            seen_ids.add(media_id)

            date_str = str(raw.get("date", "Unknown-Date"))
            items.append(
                MediaItem(
                    media_type=media_type,
                    date=date_str,
                    time=str(raw.get("time", "12:00")),
                    caption=str(raw.get("caption", "")),
                    url=str(url),
                    year=resolve_item_year(date_str, fallback_year),
                )
            )
    return items


def load_config_defaults(config_path: Path) -> dict[str, Any]:
    raw = json.loads(config_path.expanduser().read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Config file must contain a JSON object.")

    unknown = set(raw.keys()) - ALLOWED_CONFIG_KEYS
    if unknown:
        raise ValueError(f"Unknown config key(s): {', '.join(sorted(unknown))}")

    defaults: dict[str, Any] = dict(raw)
    if "out_dir" in defaults and defaults["out_dir"] is not None:
        defaults["out_dir"] = Path(defaults["out_dir"]).expanduser()
    if "stage_dir" in defaults and defaults["stage_dir"] is not None:
        defaults["stage_dir"] = Path(defaults["stage_dir"]).expanduser()
    return defaults


def build_arg_parser(defaults: Optional[dict[str, Any]] = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download and metadata-stamp Brightwheel photos and HLS videos from exported manifests."
    )
    parser.add_argument(
        "manifests",
        type=Path,
        nargs="+",
        help="One or more brightwheel_manifest_*.json files, or a directory (e.g. ~/Downloads) to auto-select the newest manifest",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional JSON config file for default options (CLI flags override config values)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path.cwd(),
        help="Base output directory (default: current working directory)",
    )
    parser.add_argument(
        "--lat",
        type=float,
        default=None,
        help="Optional daycare latitude (e.g., 37.7749); must be paired with --lon",
    )
    parser.add_argument(
        "--lon",
        type=float,
        default=None,
        help="Optional daycare longitude (e.g., -122.4194); must be paired with --lat",
    )
    parser.add_argument(
        "--timezone",
        type=str,
        default=None,
        help="Optional IANA timezone for post timestamps (e.g., America/Los_Angeles). Defaults to local system timezone.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Number of concurrent downloads (default: 4)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=3,
        help="Retry attempts for transient network errors (default: 3)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="HTTP request timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--skip-photos",
        action="store_true",
        help="Skip downloading photos",
    )
    parser.add_argument(
        "--skip-videos",
        action="store_true",
        help="Skip downloading videos",
    )
    parser.add_argument(
        "--stage-new",
        action="store_true",
        help="Also place newly downloaded files into <out-dir>/to_upload/<YYYY-MM-DD>/ for easy drag-and-drop to Google Photos",
    )
    parser.add_argument(
        "--stage-dir",
        type=Path,
        default=None,
        help="Custom folder to stage newly downloaded files (implies --stage-new)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview what would be downloaded without making network requests or writing files",
    )
    if defaults:
        parser.set_defaults(**defaults)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Pre-parse --config so config values act as defaults overridden by explicit CLI flags
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--config", type=Path, default=None)
    pre_args, _ = pre_parser.parse_known_args(argv)

    config_defaults: dict[str, Any] = {}
    if pre_args.config is not None:
        cfg_path = pre_args.config.expanduser()
        if not cfg_path.is_file():
            print(f"error: Config file not found: {cfg_path}", file=sys.stderr)
            return 2
        try:
            config_defaults = load_config_defaults(cfg_path)
        except Exception as e:
            print(f"error: Invalid config file {cfg_path}: {e}", file=sys.stderr)
            return 2

    parser = build_arg_parser(defaults=config_defaults)
    args = parser.parse_args(argv)

    args.out_dir = args.out_dir.expanduser()
    if args.stage_dir is not None:
        args.stage_dir = args.stage_dir.expanduser()

    if (args.lat is None) != (args.lon is None):
        parser.error("--lat and --lon must be provided together.")
    if args.lat is not None and not (-90.0 <= args.lat <= 90.0):
        parser.error("--lat must be between -90 and 90.")
    if args.lon is not None and not (-180.0 <= args.lon <= 180.0):
        parser.error("--lon must be between -180 and 180.")
    if args.workers < 1:
        parser.error("--workers must be at least 1.")

    tz: Optional[ZoneInfo] = None
    if args.timezone:
        try:
            tz = ZoneInfo(args.timezone)
        except Exception as e:
            parser.error(f"Invalid --timezone '{args.timezone}': {e}")

    try:
        manifest_paths = resolve_manifest_inputs(args.manifests)
    except FileNotFoundError as e:
        parser.error(str(e))

    items = load_manifest_items(manifest_paths)
    if args.skip_photos:
        items = [i for i in items if i.media_type != "photo"]
    if args.skip_videos:
        items = [i for i in items if i.media_type != "video"]

    if not items:
        log("No matching media items found in the provided manifest(s).")
        return 0

    has_photos = any(i.media_type == "photo" for i in items)
    has_videos = any(i.media_type == "video" for i in items)

    if has_photos and not HAS_PIEXIF and not args.dry_run:
        log("[note] 'piexif' not installed — photos will skip EXIF stamping. Run: pip install -r requirements.txt")

    ffmpeg_bin: Optional[str] = None
    if has_videos and not args.dry_run:
        ffmpeg_bin = find_ffmpeg()
        if ffmpeg_bin is None:
            log(
                "[error] 'ffmpeg' is required to download Brightwheel videos but was not found on PATH.\n"
                "        Install it first (macOS: brew install ffmpeg, Windows: winget install Gyan.FFmpeg, "
                "Ubuntu/WSL: sudo apt install ffmpeg), or re-run with --skip-videos."
            )
            return 1

    stage_dir: Optional[Path] = None
    if args.stage_dir is not None:
        stage_dir = args.stage_dir
    elif args.stage_new:
        today_str = datetime.now().strftime("%Y-%m-%d")
        stage_dir = args.out_dir / "to_upload" / today_str

    # Ensure target year directories exist upfront
    if not args.dry_run:
        for item in items:
            if item.media_type == "photo":
                (args.out_dir / "photos" / item.year).mkdir(parents=True, exist_ok=True)
            else:
                (args.out_dir / "videos" / item.year).mkdir(parents=True, exist_ok=True)

    total = len(items)
    photo_total = sum(1 for i in items if i.media_type == "photo")
    video_total = sum(1 for i in items if i.media_type == "video")
    log(
        f"Processing {total} item(s) ({photo_total} photos, {video_total} videos) "
        f"with {args.workers} worker(s)..."
    )

    def process_one(item: MediaItem) -> ProcessResult:
        dt = parse_local_datetime(item.date, item.time, tz=tz)
        try:
            if item.media_type == "photo":
                photo_dir = args.out_dir / "photos" / item.year
                return download_photo(
                    item,
                    photo_dir,
                    dt,
                    args.lat,
                    args.lon,
                    args.timeout,
                    args.retries,
                    args.dry_run,
                    stage_dir=stage_dir,
                )
            video_dir = args.out_dir / "videos" / item.year
            return download_video(
                item,
                video_dir,
                dt,
                args.lat,
                args.lon,
                args.timeout,
                args.retries,
                args.dry_run,
                stage_dir=stage_dir,
                ffmpeg_bin=ffmpeg_bin or "ffmpeg",
            )
        except Exception as e:
            return ProcessResult(item=item, status="fail", error=str(e))

    counts = {"ok": 0, "skip": 0, "dry-run": 0, "fail": 0}
    staged_count = 0
    failures: list[ProcessResult] = []
    completed = 0

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(process_one, item) for item in items]
        for future in as_completed(futures):
            result = future.result()
            completed += 1
            counts[result.status] += 1
            if result.staged_path is not None:
                staged_count += 1
            if result.status == "fail":
                failures.append(result)
                log(
                    f"[{completed}/{total}] [fail] {result.item.media_type} "
                    f"({result.item.date}): {result.error}"
                )
            else:
                label = result.path.name if result.path else result.item.url
                log(f"[{completed}/{total}] [{result.status:7s}] {label}")

    log(
        f"\nFinished — Downloaded: {counts['ok']}, Skipped: {counts['skip']}, "
        f"Failed: {counts['fail']}"
        + (f", Dry-run: {counts['dry-run']}" if args.dry_run else "")
    )
    log(f"Archive directory: {args.out_dir.resolve()}")
    if stage_dir and staged_count > 0:
        log(f"Ready for upload ({staged_count} new file(s)): {stage_dir.resolve()}")

    if failures:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
