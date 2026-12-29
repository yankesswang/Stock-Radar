import json
from datetime import date

from backend.app.routers import finance_digest as digest


def test_note_covers(tmp_path, monkeypatch):
    monkeypatch.setattr(digest, "DIGEST_DIR", tmp_path)
    monkeypatch.setattr(digest, "_cache", {})
    monkeypatch.setattr(digest, "load_check", lambda item: None)
    day = date.today().isoformat()
    url = "https://substackcdn.com/image/fetch/$s_!abc!,w_1456/chart.png"
    items = [
        {"content": f"[來源](https://example.org)\n![圖]({url})\n![](https://example.org/b.png)"},
        {"content": "![缺圖](javascript:bad)"},
        {},
    ]
    (tmp_path / f"{day}.json").write_text(json.dumps({"items": items}))
    recent = digest.load_recent_items()
    assert all("content" not in item for item in recent)
    for rows in (recent, digest._load(day)["items"]):
        assert [item["cover_url"] for item in rows] == [url, None, None]


def test_rss_covers_accumulate_and_fill_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(digest, "COVERS_PATH", tmp_path / "covers.json")
    feed = {"url": "https://a.example/p/1", "source": "Market Viewpoint", "source_cover_url": "logo.png"}
    digest._save_covers([{**feed, "cover_url": "one.png"}])
    digest._save_covers([{**feed, "url": "https://a.example/p/2", "cover_url": "two.png"}])
    rows = digest._with_covers([
        {"url": "https://a.example/p/1?utm=x", "source": "Market Viewpoint", "cover_url": None},
        {"url": "https://a.example/p/2", "source": "Market Viewpoint", "cover_url": "own.png"},
        {"url": "https://a.example/p/3", "source": "Market Viewpoint (M觀點)", "cover_url": None},
        {"url": "", "source": "x.com"},
    ])
    assert [r["cover_url"] for r in rows] == ["one.png", "own.png", None, None]
    assert [r["source_cover_url"] for r in rows] == ["logo.png", "logo.png", "logo.png", None]
