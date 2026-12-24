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
