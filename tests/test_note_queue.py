import json
import sqlite3
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from backend.app.routers import note_queue as nq


def test_unavailable_is_not_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(nq, "ROOT", tmp_path)
    monkeypatch.setattr(nq, "DIGEST", tmp_path)
    data = nq.queue()
    assert data["online"] is None and len(data["warnings"]) == 3
    assert not list(tmp_path.iterdir())


def test_article_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(nq, "DIGEST", tmp_path)
    job = {"article": {"title": "Test", "fullContent": "private"}, "after": 2000000000000}
    (tmp_path / "finance-queue.json").write_text(json.dumps({"jobs": {"x": job}}))
    (row,) = nq._articles("finance", "Finance")
    assert row["status"] == "retrying" and row["retryAt"]
    assert "private" not in str(row) and not row["actions"]


@pytest.mark.parametrize(
    "key,stage,action,path",
    [
        ("yt-2", "轉錄", "retry", "yt/workspace/catalog/jobs/2/retry"),
        ("yt-2", "生成筆記", "cancel", "yt/workspace/catalog/transcripts/2/note/cancel"),
        ("job-3", "製作筆記", "retry", "podcasts/episodes/abc/note"),
        ("job-3", "製作筆記", "cancel", "jobs/3/cancel"),
    ],
)
def test_manage(monkeypatch, key, stage, action, path):
    row = {"id": key, "stage": stage, "_episode": "abc", "actions": [action]}
    monkeypatch.setattr(nq, "snapshot", lambda: {"items": [row]})
    session = MagicMock()
    monkeypatch.setattr(nq.requests, "Session", session)
    post = session.return_value.__enter__.return_value.post
    post.return_value.status_code = 202
    post.return_value.json.return_value = {"created": [4]}
    assert nq.manage(key, action)["ok"]
    assert post.call_args.args == (nq.ORIGIN + "/api/" + path,)
    row["actions"] = []
    with pytest.raises(HTTPException, match="409"):
        nq.manage(key, action)
    assert post.call_count == 1


def test_drained_article_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(nq, "DIGEST", tmp_path)
    (tmp_path / "finance-digest.lock").touch()
    assert not list(nq._articles("mimi", "Mimi"))
    (tmp_path / "mimi-queue.json.scan").touch()
    assert next(nq._articles("mimi", "Mimi"))["stage"] == "掃描"


def test_check_batch(tmp_path, monkeypatch):
    monkeypatch.setattr(nq, "BATCHES", tmp_path)
    batch = tmp_path / "week"
    batch.mkdir()
    meta = dict(titles={"private": "title"}, unit="weekly", created="2026-12-28T00:00:00Z")
    (batch / "note-batch.json").write_text(json.dumps(meta))
    rows = [dict(url="private", date="2026-12-22", state="running", symbols=["MSI"])]
    (batch / "progress.json").write_text(json.dumps(rows))
    row, = nq._check_batches()
    assert row["source"] == "GCC" and row["message"] == "MSI"
    assert row["actions"] == [] and "url" not in row
    assert row["href"] == "/finance-digest?date=2026-12-22&note=private"


def test_article_href():
    row = dict(url="https://x.com/p/%E4%B8%AD?a=1#b", date="2026-12-22")
    assert nq._article_href(row) == "/finance-digest?date=2026-12-22&note=%25E4%25B8%25AD"
    assert nq._article_href({**row, "vault": "abc"}) == "/finance-digest?vault=abc"


def test_note_href(tmp_path, monkeypatch):
    monkeypatch.setattr(nq.settings, "DATA_DIR", tmp_path)
    assert nq._note_href("video-notes", "abc") is None
    assert nq._note_href("podcast-notes", None) is None
    (tmp_path / "video-notes/abc").mkdir(parents=True)
    (tmp_path / "video-notes/abc/note.json").touch()
    assert nq._note_href("video-notes", "abc") == "/video-notes/abc"


def test_only_investment_channels(tmp_path, monkeypatch):
    monkeypatch.setattr(nq, "ROOT", tmp_path)
    monkeypatch.setattr(nq, "CHANNELS", {"Invest"})
    (tmp_path / "yt_studio").mkdir()
    with sqlite3.connect(tmp_path / "yt_studio/yt_automation.db") as yt:
        yt.executescript("""
            CREATE TABLE channels(id, name); INSERT INTO channels VALUES (1,'Invest'),(2,'Coding');
            CREATE TABLE videos(id, title, channel_id); INSERT INTO videos VALUES ('a','A',1),('b','B',2),('c','C',NULL);
            CREATE TABLE jobs(id, video_id, stage, status, error, current_step, cancel_requested, created_at);
            INSERT INTO jobs SELECT rowid, id, 'transcribe', 'queued', NULL, NULL, 0, '2026-12-28 00:00:00' FROM videos;
        """)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE runtime_controls(name, value)")
    con.executemany("INSERT INTO runtime_controls VALUES (?,?)", [
        (f"yt_workspace_auto_note:{i}", json.dumps({"job_id": i, "status": "armed"})) for i in (1, 2, 3)])
    assert [r["title"] for r in nq._videos(con)] == ["A"]
