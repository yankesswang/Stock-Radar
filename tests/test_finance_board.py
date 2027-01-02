from fastapi import HTTPException

from backend.app.routers import finance_digest as fd


def bar(day, close, high=None):
    return {"time": day, "open": close, "high": high or close, "low": close, "close": close, "volume": 1}


def test_board(monkeypatch):
    series = {"LMT": [bar("2026-12-30", 100, 200), bar("2026-12-31", 110), bar("2027-01-04", 121)], "STN": [bar("2027-01-04", 50)]}

    def prices(t):
        if t not in series:
            raise HTTPException(status_code=404)
        return {"bars": series[t]}
    monkeypatch.setattr(fd, "note_prices", prices)
    monkeypatch.setattr(fd, "_earnings_cache", {})
    monkeypatch.setattr(fd, "_load_registry", lambda: ({}, {}))
    monkeypatch.setattr(fd, "_fetch_earnings", lambda t, *_: [{"date": "2999-01-26" if t == "LMT" else "2020-01-01",
                                                              "status": "upcoming" if t == "LMT" else "reported"}])
    items = fd.note_board(tickers="lmt,STN,R7,NOPE", since="2027-01-01")["items"]
    assert items["LMT"] == {"price": 121, "as_of": "2027-01-04", "change": 10.0, "since": 10.0, "from_high": -39.5, "earnings": "2999-01-26"}
    assert items["STN"]["change"] is None and items["STN"]["since"] is None and items["STN"]["earnings"] is None
    assert set(items) == {"LMT", "STN"}
    # 發文後還沒有新的交易日
    assert fd.note_board(tickers="LMT", since="2027-01-05")["items"]["LMT"]["since"] is None


def test_a_draft_with_a_cut_short_url_is_not_listed_as_a_new_article(monkeypatch, tmp_path):
    site = "https://mviewpoint.substack.com/p/"
    for name, url, day in (("cut", "m362neoc", "2026-12-18"), ("other-day", "m36", "2026-12-17"), ("new", "m370", "2026-12-18")):
        (tmp_path / f"{name}.md").write_text(f'---\ntitle: "{name}"\ndate: "{day}"\nurl: "{site}{url}"\n---\n', encoding="utf-8")
    monkeypatch.setattr(fd, "RAW_ARTICLES_DIR", tmp_path)
    monkeypatch.setattr(fd, "load_recent_items", lambda *_: [])
    monkeypatch.setattr(fd, "_load_rss_catalog", lambda: [])
    monkeypatch.setattr(fd, "_load_vault_articles", lambda: ([{"date": "2026-12-18", "title": "real", "url": site + "m362neocloud-openai-agent"}], {}))
    titles = {i["title"] for i in fd.recent_digests(days=3650, include_unnoted=True)["items"]}
    assert titles == {"real", "other-day", "new"}
