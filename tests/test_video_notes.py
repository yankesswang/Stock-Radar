import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.routers import video_notes


class VideoNotesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "video-notes"
        for attr, val in (("NOTES_DIR", self.root), ("YT_CATALOG_DB", Path(tmp.name) / "missing.db")):
            patch = mock.patch.object(video_notes, attr, val)
            patch.start()
            self.addCleanup(patch.stop)
        app = FastAPI()
        app.include_router(video_notes.router, prefix="/api/video-notes")
        self.client = TestClient(app)

    def _add(self, video_id, date, channel="視野環球財經"):
        (self.root / video_id).mkdir(parents=True)
        (self.root / video_id / "note.json").write_text(json.dumps(
            {"video_id": video_id, "channel": channel, "title": "t", "date": date, "tldr": {"核心主張": "重點"}, "sections": [{"images": [{"file": "a.jpg"}]}]}))
        (self.root / video_id / "a.jpg").write_bytes(b"jpg")

    def test_only_selected_channels_are_indexed(self):
        for i, name in enumerate(["MacroMicro財經M平方", "美投讲美股（美投君）", "視野環球財經", "a16z", ""]):
            self._add(f"note_{i}", "2026-12-24", name)
        items = self.client.get("/api/video-notes").json()["items"]
        self.assertEqual({n["video_id"] for n in items}, {"note_0", "note_1", "note_2"})
        self.assertEqual(self.client.get("/api/video-notes/note_3").status_code, 200)

    def test_long_notes_say_which_summary_format_they_have(self):
        market, points = {"stance": "觀望"}, ["a", "b", "c"]
        cases = [({"duration_sec": 3000, "market": market, "tldr": {"核心重點": points}}, "old"),
                 ({"duration_sec": 3000, "tldr": {"核心重點": points * 2}}, "old"),
                 ({"duration_sec": 3000, "market": market, "tldr": {"核心重點": points * 2}}, "new"),
                 ({"duration_sec": 3000, "market": market, "tldr": {"核心重點": points, "另一面": "x"}}, "new"),
                 ({"duration_sec": 1500, "market": market, "tldr": {"核心重點": points}}, None)]
        for note, expected in cases:
            self.assertEqual(video_notes.brief_version(note), expected)
        self._add("some_video", "2026-12-24")
        self.assertIn("brief_version", self.client.get("/api/video-notes/some_video").json())

    def test_empty(self):
        self.assertEqual(self.client.get("/api/video-notes").json(), {"items": []})

    def test_list_is_newest_first_and_skips_broken_notes(self):
        self._add("older_video", "2026-12-01")
        self._add("newer_video", "2026-12-23")
        (self.root / "broken_video").mkdir()
        (self.root / "broken_video" / "note.json").write_text("{")
        items = self.client.get("/api/video-notes").json()["items"]
        self.assertEqual([i["video_id"] for i in items], ["newer_video", "older_video"])
        self.assertEqual((items[0]["summary"], items[0]["images"]), ("重點", 1))

    def test_note_and_image(self):
        self._add("newer_video", "2026-12-23")
        self.assertEqual(self.client.get("/api/video-notes/newer_video").json()["title"], "t")
        self.assertEqual(self.client.get("/api/video-notes/newer_video/images/a.jpg").content, b"jpg")

    def test_levels_come_from_the_newest_video(self):
        for video, date, low in (("older_video", "2026-12-01", 90), ("newer_video", "2026-12-23", 111)):
            self._add(video, date)
            path = self.root / video / "note.json"
            path.write_text(json.dumps({**json.loads(path.read_text()), "tickers": ["NVDA"], "chart_levels": [{"symbol": "NVDA", "price": 130, "bands": [{"low": low, "confirmed": True}]}],
                                         "sections": [{"title": "NVDA 觀望", "takeaway": "等突破"}, {"title": "其他", "takeaway": "x"}]}))
        got = self.client.get("/api/video-notes/levels/nvda").json()["levels"]
        self.assertEqual((got["date"], got["bands"][0]["low"]), ("2026-12-23", 111))
        self.assertIsNone(self.client.get("/api/video-notes/levels/AAPL").json()["levels"])

        self.assertEqual([(s["symbol"], s["videos"]) for s in self.client.get("/api/video-notes/stocks").json()["items"]], [("NVDA", 2)])
        stock = self.client.get("/api/video-notes/stocks/NVDA").json()
        self.assertEqual([[p["text"] for p in m["points"]] for m in stock["mentions"]], [["等突破"], ["等突破"]])
        self.assertEqual(self.client.get("/api/video-notes/stocks/AAPL").json(), {"levels": None, "mentions": []})

    def test_two_names_of_one_company_are_one_stock(self):
        self._add("newer_video", "2026-12-23")
        path = self.root / "newer_video" / "note.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "tickers": ["GOOGL"], "chart_levels": [
            {"symbol": "GOOG", "price": 1, "bands": [{"low": 1, "confirmed": True}]}]}))
        self.assertEqual(self.client.get("/api/video-notes/levels/GOOG").json(), self.client.get("/api/video-notes/levels/GOOGL").json())
        self.assertEqual(self.client.get("/api/video-notes/stocks/GOOGL").json()["levels"]["symbol"], "GOOGL")

    def test_nothing_outside_the_folder_is_served(self):
        self._add("newer_video", "2026-12-23")
        for url in ("newer_video/images/note.json", "newer_video/images/..%2Fnote.json", "missing_video", "newer_video/images/b.jpg"):
            self.assertEqual(self.client.get(f"/api/video-notes/{url}").status_code, 404, url)


if __name__ == "__main__":
    unittest.main()
