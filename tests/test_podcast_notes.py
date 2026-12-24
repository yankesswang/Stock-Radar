import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.routers import podcast_notes


class PodcastNotesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "podcast-notes"
        for attr, val in (
            ("NOTES_DIR", self.root),
            ("DIGITAL_KOL_DB", Path(tmp.name) / "missing.db"),
            ("DIGITAL_KOL_PODCASTS_DIR", Path(tmp.name) / "missing_episodes"),
        ):
            patch = mock.patch.object(podcast_notes, attr, val)
            patch.start()
            self.addCleanup(patch.stop)
        app = FastAPI()
        app.include_router(podcast_notes.router, prefix="/api/podcast-notes")
        self.client = TestClient(app)

    def _add(self, episode_id, date, **extra):
        (self.root / episode_id).mkdir(parents=True)
        payload = {
            "episode_id": episode_id,
            "title": f"{date} 股癌｜測試集數",
            "channel": "Gooaye 股癌",
            "date": date,
            "tldr": {"核心主張": "核心重點"},
            "tickers": [],
            "sections": [{"title": "重點", "summary": "摘要"}],
            **extra,
        }
        (self.root / episode_id / "note.json").write_text(json.dumps(payload), encoding="utf-8")

    def test_empty(self):
        self.assertEqual(self.client.get("/api/podcast-notes").json(), {"items": []})

    def test_list_is_newest_first_and_skips_broken_notes(self):
        self._add("ep_older_123456", "2026-12-01")
        self._add("ep_newer_123456", "2026-12-23")
        (self.root / "broken_ep_1234").mkdir()
        (self.root / "broken_ep_1234" / "note.json").write_text("{")
        items = self.client.get("/api/podcast-notes").json()["items"]
        self.assertEqual([i["episode_id"] for i in items], ["ep_newer_123456", "ep_older_123456"])
        self.assertEqual((items[0]["summary"], items[0]["sections"]), ("核心重點", 1))

    def test_stock_mentions_and_aliases(self):
        self._add(
            "ep_nvda_tsmc_1",
            "2026-12-20",
            tickers=["NVDA", "TSMC"],
            calls=[{"標的": "TSMC", "看法": "偏多", "理由": "先進製程滿載", "做法": "拉回布局"}],
            sections=[
                {"title": "TSMC 產能擴充", "ticker": "TSMC", "takeaway": "營收動能強"},
                {"title": "閒聊", "summary": "無關個股"},
            ],
        )
        tsm = self.client.get("/api/podcast-notes/stocks/TSM").json()
        self.assertEqual(len(tsm["mentions"]), 1)
        self.assertEqual(tsm["mentions"][0]["call"]["看法"], "偏多")
        self.assertEqual(tsm["mentions"][0]["points"][0]["text"], "營收動能強")
        self.assertEqual(self.client.get("/api/podcast-notes/stocks/AAPL").json(), {"mentions": []})

    def test_invalid_or_missing_episode(self):
        self._add("ep_valid_123456", "2026-12-23")
        self.assertEqual(self.client.get("/api/podcast-notes/ep_valid_123456").status_code, 200)
        self.assertEqual(self.client.get("/api/podcast-notes/missing_ep_1234").status_code, 404)
        self.assertEqual(self.client.get("/api/podcast-notes/bad").status_code, 400)

    def test_transcript_endpoint(self):
        self._add("ep_tx_1234567", "2026-12-23")
        (self.root / "ep_tx_1234567" / "transcript.txt").write_text("[00:08] 測試逐字稿內容", encoding="utf-8")
        res = self.client.get("/api/podcast-notes/ep_tx_1234567/transcript")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["transcript"], "[00:08] 測試逐字稿內容")
        self.assertEqual(self.client.get("/api/podcast-notes/missing_ep_1234/transcript").status_code, 404)


if __name__ == "__main__":
    unittest.main()
