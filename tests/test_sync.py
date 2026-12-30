"""Sync tests against a fake ReelForge Car Trip API (python -m unittest)."""

import hashlib
import json
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from backseat.config import Config
from backseat.sync import Library, Server, sync


class FakeReelForge:
    """Serves /ReelForge/Car/Manifest, /Files/<id> (with Range) and posters; records device reports."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.meta: dict[str, dict] = {}
        self.reports: list[dict] = []
        self.ranges: list[str] = []
        self.corrupt: set[str] = set()
        self.cut_after: dict[str, int] = {}  # id -> bytes to send before dropping the connection
        self.token_seen = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                fake.token_seen = self.headers.get("Authorization")
                if self.path == "/ReelForge/Car/Manifest":
                    # PascalCase, dashed GUIDs and an upper-case SHA-256: what ReelForge (inside Jellyfin) really sends.
                    items = []
                    for i, data in fake.files.items():
                        meta = {k[:1].upper() + k[1:]: v for k, v in fake.meta[i].items()}
                        items.append({**meta, "ItemId": str(uuid.UUID(i)), "SizeBytes": len(data),
                                      "Sha256": hashlib.sha256(data).hexdigest().upper(),
                                      "FileUrl": f"/ReelForge/Car/Files/{i}",
                                      "PosterUrl": f"/Items/{i}/Images/Primary?maxHeight=480"})
                    return self.send(200, json.dumps({"GeneratedUtc": "now", "Items": items, "Pending": 2}).encode())
                if self.path.startswith("/ReelForge/Car/Files/"):
                    i = self.path.rsplit("/", 1)[1]
                    data = fake.files[i]
                    if i in fake.corrupt:
                        data = b"X" + data[1:]
                    rng = self.headers.get("Range")
                    if rng:
                        fake.ranges.append(rng)
                        start = int(rng.split("=")[1].split("-")[0])
                        body = data[start:]
                        self.send_response(206)
                        self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                    else:
                        body = data
                        self.send_response(200)
                    if i in fake.cut_after:
                        cut = fake.cut_after.pop(i)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body[:cut])
                        self.wfile.flush()
                        self.connection.close()
                        return
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.startswith("/Items/"):
                    return self.send(200, b"\xff\xd8poster")
                self.send(404, b"")

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                fake.reports.append(json.loads(self.rfile.read(n)))
                self.send(204, b"")

            def send(self, code, body):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def add(self, title, size=300_000, **meta):
        i = uuid.uuid4().hex
        self.files[i] = bytes((n * 7 + len(title)) % 256 for n in range(size))
        self.meta[i] = {"title": title, "kind": "movie", "durationSeconds": 3600, "kids": ["ava"], **meta}
        return i


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeReelForge()
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(server_url=self.fake.url, api_key="secret", media_dir=Path(self.tmp.name) / "media",
                          player_name="backseat", min_free_gb=0)

    def tearDown(self):
        self.fake.httpd.shutdown()
        self.tmp.cleanup()

    def run_sync(self, **kw):
        return sync(self.cfg, server=Server(self.cfg), check_ssid=False, **kw)

    def test_downloads_new_shows_writes_library_and_reports(self):
        a = self.fake.add("Moon Camp")
        b = self.fake.add("Rocket Pups S01E04", kind="episode", seriesName="Rocket Pups", season=1, episode=4)
        r = self.run_sync()

        self.assertEqual(sorted(r.downloaded), ["Moon Camp", "Rocket Pups S01E04"])
        lib = Library(self.cfg.media_dir)
        self.assertEqual(lib.video(a).read_bytes(), self.fake.files[a])
        self.assertTrue(lib.poster(b).exists())
        index = json.loads(lib.index.read_text())
        self.assertEqual({e["itemId"] for e in index["items"]}, {a, b})
        self.assertEqual(r.pending_on_server, 2)

        report = self.fake.reports[-1]
        self.assertEqual(report["Name"], "backseat")
        self.assertEqual(sorted(report["HaveItemIds"]), sorted([a, b]))
        # Which copy: so ReelForge can delete its own once every player has exactly this one.
        self.assertEqual(report["HaveSha256"], {i: hashlib.sha256(self.fake.files[i]).hexdigest() for i in (a, b)})
        self.assertIn('Token="secret"', self.fake.token_seen)

    def test_downloads_in_the_order_kids_picked_not_by_size(self):
        # ReelForge lists ready shows in pick order; a big movie picked first still comes first.
        self.fake.add("Moon Camp (picked first)", size=600_000)
        self.fake.add("Rocket Pups S01E01", size=100_000)
        self.fake.add("Rocket Pups S01E02", size=100_000)
        r = self.run_sync()
        self.assertEqual(r.downloaded, ["Moon Camp (picked first)", "Rocket Pups S01E01", "Rocket Pups S01E02"])

    def test_second_run_downloads_nothing(self):
        self.fake.add("Moon Camp")
        self.run_sync()
        r = self.run_sync()
        self.assertEqual(r.downloaded, [])
        self.assertEqual(r.failed, [])

    def test_unpicked_shows_are_deleted(self):
        a = self.fake.add("Moon Camp")
        b = self.fake.add("Castle Quest")
        self.run_sync()
        del self.fake.files[a]
        r = self.run_sync()

        lib = Library(self.cfg.media_dir)
        self.assertEqual(r.deleted, ["Moon Camp"])
        self.assertFalse(lib.video(a).exists())
        self.assertFalse(lib.poster(a).exists())
        self.assertTrue(lib.video(b).exists())
        self.assertEqual(self.fake.reports[-1]["HaveItemIds"], [b])

    def test_bad_checksum_is_thrown_away(self):
        a = self.fake.add("Moon Camp")
        self.fake.corrupt.add(a)
        r = self.run_sync()

        lib = Library(self.cfg.media_dir)
        self.assertEqual(r.failed, ["Moon Camp"])
        self.assertFalse(lib.video(a).exists())
        self.assertFalse(lib.part(a).exists())
        self.assertEqual(json.loads(lib.index.read_text())["items"], [])

    def test_interrupted_download_resumes_from_where_it_stopped(self):
        a = self.fake.add("Moon Camp", size=500_000)
        self.fake.cut_after[a] = 200_000
        first = self.run_sync()
        self.assertEqual(first.failed, ["Moon Camp"])
        lib = Library(self.cfg.media_dir)
        self.assertEqual(lib.part(a).stat().st_size, 200_000)

        second = self.run_sync()
        self.assertEqual(second.downloaded, ["Moon Camp"])
        self.assertEqual(self.fake.ranges, ["bytes=200000-"])
        self.assertEqual(lib.video(a).read_bytes(), self.fake.files[a])

    def test_stops_before_filling_the_drive(self):
        self.fake.add("Moon Camp")
        self.cfg.min_free_gb = 10**9  # a reserve no disk has
        r = self.run_sync()
        self.assertEqual(r.skipped_for_space, ["Moon Camp"])
        self.assertEqual(r.downloaded, [])

    def test_skips_when_not_on_home_wifi(self):
        self.fake.add("Moon Camp")
        self.cfg.home_ssids = ["HardyHome"]
        r = sync(self.cfg, server=Server(self.cfg), ssid="Gas Station Free WiFi")
        self.assertEqual(r.downloaded, [])
        self.assertEqual(self.fake.reports, [])

        r = sync(self.cfg, server=Server(self.cfg), ssid="HardyHome")
        self.assertEqual(r.downloaded, ["Moon Camp"])


if __name__ == "__main__":
    unittest.main()
