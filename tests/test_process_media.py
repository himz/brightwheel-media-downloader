import io
import json
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import process_media as pm


class TestNamingAndDetection(unittest.TestCase):
    def test_derive_media_id_ignores_expiring_query_params(self):
        url_march = (
            "https://d123.cloudfront.net/media_images/abc123/photo.jpg"
            "?Expires=1700000000&Signature=AAA"
        )
        url_june = (
            "https://d123.cloudfront.net/media_images/abc123/photo.jpg"
            "?Expires=1800000000&Signature=BBB"
        )
        self.assertEqual(pm.derive_media_id(url_march), pm.derive_media_id(url_june))
        self.assertEqual(len(pm.derive_media_id(url_march)), 10)

    def test_build_media_stem_deterministic_and_safe(self):
        url = "https://cdn.example.com/media_images/42/img.jpg?sig=1"
        stem = pm.build_media_stem("2026-03-15", "09:42", url)
        self.assertRegex(stem, r"^2026-03-15_0942_[0-9a-f]{10}$")

        fallback = pm.build_media_stem("bad-date", "bad-time", url)
        self.assertTrue(fallback.startswith("Unknown-Date_1200_"))

    def test_resolve_item_year_uses_item_date_for_cross_year_runs(self):
        self.assertEqual(pm.resolve_item_year("2025-12-28", "since_2025-12-15"), "2025")
        self.assertEqual(pm.resolve_item_year("2026-01-05", "since_2025-12-15"), "2026")
        self.assertEqual(pm.resolve_item_year("Unknown-Date", "2026"), "2026")

    def test_detect_image_extension_magic_bytes_and_fallbacks(self):
        self.assertEqual(pm.detect_image_extension(b"\xff\xd8\xff\xe0rest"), ".jpg")
        self.assertEqual(pm.detect_image_extension(b"\x89PNG\r\n\x1a\nrest"), ".png")
        self.assertEqual(pm.detect_image_extension(b"RIFF\x00\x00\x00\x00WEBPrest"), ".webp")
        self.assertEqual(pm.detect_image_extension(b"GIF89arest"), ".gif")
        self.assertEqual(pm.detect_image_extension(b"\x00\x00\x00\x18ftypheicrest"), ".heic")
        self.assertEqual(
            pm.detect_image_extension(b"unknown", content_type="image/png; charset=utf-8"),
            ".png",
        )
        self.assertEqual(
            pm.detect_image_extension(b"unknown", url="https://cdn.example.com/a.webp?sig=1"),
            ".webp",
        )
        self.assertEqual(pm.detect_image_extension(b"unknown"), ".jpg")


class TestDateTimeAndGps(unittest.TestCase):
    def test_parse_local_datetime_with_timezone(self):
        tz = ZoneInfo("America/Los_Angeles")
        dt_winter = pm.parse_local_datetime("2026-01-15", "14:30", tz=tz)
        self.assertIsNotNone(dt_winter)
        self.assertEqual(pm.format_utc_offset(dt_winter), "-08:00")
        self.assertEqual(
            dt_winter.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "2026-01-15T22:30:00Z",
        )

        dt_summer = pm.parse_local_datetime("2026-07-15", "14:30", tz=tz)
        self.assertEqual(pm.format_utc_offset(dt_summer), "-07:00")

        self.assertIsNone(pm.parse_local_datetime("Unknown-Date", "12:00", tz=tz))

    def test_gps_dms_and_iso6709(self):
        dms = pm.to_dms_rational(-122.4194)
        self.assertEqual(dms[0], (122, 1))
        self.assertEqual(dms[1], (25, 1))
        self.assertAlmostEqual(dms[2][0] / dms[2][1], 9.84, places=2)
        self.assertEqual(pm.format_iso6709(37.7749, -122.4194), "+37.7749-122.4194/")


class TestHlsPatching(unittest.TestCase):
    def test_patch_media_playlist_segments_and_tag_uris(self):
        playlist_url = "https://cdn.example.com/hls/vid1/index.m3u8?Policy=abc&Signature=xyz"
        m3u8 = "\n".join(
            [
                "#EXTM3U",
                "#EXT-X-VERSION:3",
                '#EXT-X-KEY:METHOD=AES-128,URI="enc.key"',
                '#EXT-X-MAP:URI="init.mp4"',
                "#EXTINF:4.0,",
                "seg001.ts",
                "#EXTINF:4.0,",
                "https://cdn.example.com/hls/vid1/seg002.ts?already=1",
                "#EXT-X-ENDLIST",
            ]
        )
        patched = pm.patch_m3u8_content(m3u8, playlist_url)
        self.assertIn(
            'URI="https://cdn.example.com/hls/vid1/enc.key?Policy=abc&Signature=xyz"',
            patched,
        )
        self.assertIn(
            'URI="https://cdn.example.com/hls/vid1/init.mp4?Policy=abc&Signature=xyz"',
            patched,
        )
        self.assertIn(
            "https://cdn.example.com/hls/vid1/seg001.ts?Policy=abc&Signature=xyz",
            patched,
        )
        self.assertIn(
            "https://cdn.example.com/hls/vid1/seg002.ts?already=1",
            patched,
        )

    def test_resolve_master_playlist_picks_highest_bandwidth_variant(self):
        master_url = "https://cdn.example.com/hls/vid1/master.m3u8?sig=SECRET"
        master_body = "\n".join(
            [
                "#EXTM3U",
                "#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360",
                "low/index.m3u8",
                "#EXT-X-STREAM-INF:BANDWIDTH=2500000,RESOLUTION=1280x720",
                "high/index.m3u8",
            ]
        ).encode("utf-8")
        high_body = "\n".join(
            [
                "#EXTM3U",
                "#EXTINF:5.0,",
                "seg000.ts",
                "#EXT-X-ENDLIST",
            ]
        ).encode("utf-8")

        fetched_urls = []

        def fake_fetch(url, timeout=30, retries=3):
            fetched_urls.append(url)
            if url == master_url:
                return master_body, "application/vnd.apple.mpegurl"
            if url == "https://cdn.example.com/hls/vid1/high/index.m3u8?sig=SECRET":
                return high_body, "application/vnd.apple.mpegurl"
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch.object(pm, "fetch_url", side_effect=fake_fetch):
            patched = pm.resolve_and_patch_m3u8(master_url)

        self.assertEqual(len(fetched_urls), 2)
        self.assertIn(
            "https://cdn.example.com/hls/vid1/high/seg000.ts?sig=SECRET",
            patched,
        )


class TestDownloadAndCli(unittest.TestCase):
    def test_fetch_url_403_reports_expired_link_without_retry(self):
        err = urllib.error.HTTPError(
            "https://cdn.example.com/p.jpg", 403, "Forbidden", hdrs=None, fp=io.BytesIO(b"")
        )
        with mock.patch("urllib.request.urlopen", side_effect=err) as mock_open:
            with self.assertRaises(pm.DownloadError) as ctx:
                pm.fetch_url("https://cdn.example.com/p.jpg", retries=3)
        self.assertIn("expired", str(ctx.exception).lower())
        self.assertEqual(mock_open.call_count, 1)

    def test_download_photo_atomic_and_skips_existing_non_jpeg(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            photo_dir = Path(tmpdir)
            item = pm.MediaItem(
                media_type="photo",
                date="2026-04-10",
                time="10:15",
                caption="Painting time!",
                url="https://cdn.example.com/media_images/1/pic?sig=1",
                year="2026",
            )
            png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
            dt = pm.parse_local_datetime(item.date, item.time, tz=ZoneInfo("UTC"))

            with mock.patch.object(pm, "fetch_url", return_value=(png_bytes, "image/png")) as mock_fetch:
                res1 = pm.download_photo(item, photo_dir, dt, None, None, 30, 1, dry_run=False)
                self.assertEqual(res1.status, "ok")
                self.assertEqual(res1.path.suffix, ".png")
                self.assertTrue(res1.path.exists())
                self.assertEqual(int(res1.path.stat().st_mtime), int(dt.timestamp()))

                # Re-running with refreshed query string must skip existing .png
                refreshed_item = pm.MediaItem(
                    media_type=item.media_type,
                    date=item.date,
                    time=item.time,
                    caption=item.caption,
                    url="https://cdn.example.com/media_images/1/pic?sig=2",
                    year=item.year,
                )
                res2 = pm.download_photo(refreshed_item, photo_dir, dt, None, None, 30, 1, dry_run=False)
                self.assertEqual(res2.status, "skip")
                self.assertEqual(res2.path, res1.path)
                self.assertEqual(mock_fetch.call_count, 1)

    def test_cli_dry_run_and_validation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            manifest_path = tmp / "brightwheel_manifest_2026.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "year": "2026",
                        "items": [
                            {
                                "type": "photo",
                                "date": "2026-05-01",
                                "time": "11:00",
                                "caption": "Snack time",
                                "url": "https://cdn.example.com/media_images/a.jpg?sig=1",
                            },
                            {
                                "type": "video",
                                "date": "2026-05-01",
                                "time": "11:15",
                                "caption": "Music class",
                                "url": "https://cdn.example.com/videos/b.m3u8?sig=1",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            exit_code = pm.main([str(manifest_path), "--out-dir", str(tmp), "--dry-run"])
            self.assertEqual(exit_code, 0)
            self.assertFalse((tmp / "photos").exists())
            self.assertFalse((tmp / "videos").exists())

            with mock.patch("sys.stderr", new_callable=io.StringIO):
                with self.assertRaises(SystemExit):
                    pm.main([str(manifest_path), "--lat", "37.25"])

    def test_stage_new_config_directory_autodetect_and_cross_year_sorting(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            downloads_dir = tmp / "downloads"
            archive_dir = tmp / "archive"
            stage_dir = tmp / "upload_batch"
            downloads_dir.mkdir()

            older_manifest = downloads_dir / "brightwheel_manifest_2025.json"
            older_manifest.write_text(json.dumps({"year": "2025", "items": []}), encoding="utf-8")

            newer_manifest = downloads_dir / "brightwheel_manifest_since_2025-12-20.json"
            newer_manifest.write_text(
                json.dumps(
                    {
                        "year": "since_2025-12-20_to_2026-01-10",
                        "items": [
                            {
                                "type": "photo",
                                "date": "2025-12-22",
                                "time": "09:30",
                                "caption": "Holiday party",
                                "url": "https://cdn.example.com/media_images/dec22.png?sig=1",
                            },
                            {
                                "type": "photo",
                                "date": "2026-01-06",
                                "time": "14:00",
                                "caption": "Back to school",
                                "url": "https://cdn.example.com/media_images/jan06.png?sig=1",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            # Ensure newer_manifest strictly has a newer mtime than older_manifest
            older_ts = newer_manifest.stat().st_mtime - 60
            pm.os.utime(older_manifest, (older_ts, older_ts))

            config_path = tmp / "config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "out_dir": str(archive_dir),
                        "stage_dir": str(stage_dir),
                        "timezone": "UTC",
                        "workers": 2,
                    }
                ),
                encoding="utf-8",
            )

            png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
            with mock.patch.object(pm, "fetch_url", return_value=(png_bytes, "image/png")):
                exit_code = pm.main(["--config", str(config_path), str(downloads_dir)])
            self.assertEqual(exit_code, 0)

            photos_2025 = list((archive_dir / "photos" / "2025").glob("*.png"))
            photos_2026 = list((archive_dir / "photos" / "2026").glob("*.png"))
            staged_files = list(stage_dir.glob("*.png"))
            self.assertEqual(len(photos_2025), 1)
            self.assertEqual(len(photos_2026), 1)
            self.assertEqual(len(staged_files), 2)

            # Clear staging dir and re-run: existing files must be skipped and NOT re-staged
            for f in staged_files:
                f.unlink()
            self.assertTrue(photos_2025[0].exists())

            with mock.patch.object(pm, "fetch_url", return_value=(png_bytes, "image/png")) as mock_fetch:
                exit_code2 = pm.main(["--config", str(config_path), str(downloads_dir)])
            self.assertEqual(exit_code2, 0)
            self.assertEqual(mock_fetch.call_count, 0)
            self.assertEqual(list(stage_dir.glob("*.png")), [])

    def test_load_config_rejects_unknown_keys(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_cfg = Path(tmpdir) / "bad.json"
            bad_cfg.write_text(json.dumps({"unknown_key": 123}), encoding="utf-8")
            with self.assertRaises(ValueError):
                pm.load_config_defaults(bad_cfg)

    def test_find_ffmpeg_prefers_bundled_binary_when_frozen(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            exe_name = "ffmpeg.exe" if pm.os.name == "nt" else "ffmpeg"
            fake_ffmpeg = tmp / exe_name
            fake_ffmpeg.write_bytes(b"fake")

            with mock.patch.object(pm.sys, "frozen", True, create=True), mock.patch.object(
                pm.sys, "_MEIPASS", str(tmp), create=True
            ):
                self.assertEqual(pm.find_ffmpeg(), str(fake_ffmpeg))

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required for MP4 metadata integration test",
    )
    def test_ffmpeg_mp4_metadata_stamping(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            hls_playlist = tmp / "stream.m3u8"
            out_mp4 = tmp / "output.mp4"

            # Create a tiny 1-second HLS stream locally
            gen_cmd = [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=64x64:d=1",
                "-c:v",
                "libx264",
                "-t",
                "1",
                "-f",
                "hls",
                "-hls_time",
                "1",
                str(hls_playlist),
            ]
            subprocess.run(gen_cmd, check=True)

            dt = pm.parse_local_datetime("2026-06-20", "15:45", tz=ZoneInfo("America/Los_Angeles"))
            cmd = pm.build_ffmpeg_command(
                hls_playlist,
                out_mp4,
                dt,
                caption="Outdoor bubbles",
                lat=37.7749,
                lon=-122.4194,
            )
            self.assertIn("-nostdin", cmd)
            subprocess.run(cmd, check=True)

            probe = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format_tags",
                    "-of",
                    "json",
                    str(out_mp4),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            tags = json.loads(probe.stdout)["format"]["tags"]
            creation_time = tags.get("creation_time", "")
            self.assertTrue(creation_time.startswith("2026-06-20T22:45:00"), creation_time)
            self.assertTrue(creation_time.endswith("Z"), creation_time)
            self.assertEqual(tags.get("com.apple.quicktime.creationdate"), "2026-06-20T15:45:00-07:00")
            self.assertEqual(tags.get("comment"), "Outdoor bubbles")
            self.assertIn("+37.7749-122.4194", tags.get("com.apple.quicktime.location.ISO6709", ""))


if __name__ == "__main__":
    unittest.main()
