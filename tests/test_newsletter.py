import json
import subprocess
from datetime import date

import pytest

from scripts import newsletter as nl

TODAY = date(2026, 12, 31)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    folder = tmp_path / "data" / "video-notes" / "v1"
    folder.mkdir(parents=True)
    (folder / "a.jpg").write_bytes(b"jpg")
    (folder / "note.json").write_text(json.dumps({
        "tldr": {"核心主張": "主張<b>", "核心重點": ["**重點**：說明"], "操作建議": "觀望"},
        "sections": [{"title": "章一", "summary": "章摘要", "content_points": ["- 細節\n  - 更細"], "images": [
            {"file": "a.jpg", "caption": "片頭"},
            {"file": "a.jpg", "observations": ["圖上一。", "圖上二。"], "explanation": "代表什麼。"},
        ]}]}), encoding="utf-8")
    digest = tmp_path / "data" / "finance-digest"
    digest.mkdir()
    (digest / "2026-12-30.json").write_text(json.dumps({"items": [{
        "url": "https://e.com/a", "tldr": "- **核心主張**：文章主張\n- **關鍵機制**：\n  - **利率**：機制說明\n- **操作建議**：作者這篇沒有給操作建議\n- **風險 / 限制**：\n  - 風險一",
    }]}), encoding="utf-8")
    kol = tmp_path / "dkol/data/yt_studio/notes/7"
    kol.mkdir(parents=True)
    (kol / "analysis.json").write_text(json.dumps({"tldr": {
        "核心主張": "K 主張。後半句", "核心重點": ["**K 小標**：K 說明"], "重要結論": "K 結論"}}), encoding="utf-8")
    note = {"date": "2026-12-30", "has_note": True}
    replies = {
        "market/overview": {"items": [{
            "ok": True, "symbol": "SPY", "label": "S&P 500", "asset_type": "ETF",
            "price": 729.61, "change_pct": -0.9, "last_date": "2026-12-30"}]},
        "macro/overview": {"items": []},
        "notifications/market-movers": {"events": []},
        "earnings/calendar": {"events": [
            {"ticker": "STZ", "date": "2027-01-06", "date_confirmed": True, "time_of_day": "AMC",
             "eps_estimate": 2.7}, {"ticker": "FAR", "date": "2027-02-01"}]},
        "finance-digest/recent?days=4": {"items": [
            {**note, "url": "https://e.com/a", "title": "文章", "source": "FOMO",
             "tldr": "- **核心**：一\n  - 細節"}]},
        "video-notes": {"items": [
            {**note, "video_id": "v1", "title": "2026-12-30 頻道｜影片", "url": "https://e.com/v"},
            {**note, "video_id": "old", "title": "舊片", "date": "2026-12-01"}]},
        "podcast-notes": {"items": [
            {**note, "episode_id": "p1", "title": "節目", "url": "https://e.com/p", "summary": "摘要"}]},
    }
    replies["yt/digest/today"] = {"items": [
        {"video_id": v, "job_id": 7, "channel_name": "YC", "title": f"片 {v}", "score": 80,
         "upload_date": "2026-12-30"} for v in ("k1", "v1", "k2", "k3", "k4", "k5")]}
    monkeypatch.setattr(nl, "api", lambda path, base="": replies[path])
    monkeypatch.setattr(nl, "thumbnail", lambda video_id: f"https://i.ytimg.com/vi/{video_id}/hq720.jpg")
    monkeypatch.setattr(nl, "avatar", lambda video_id: f"https://yt3.ggpht.com/{video_id}=s88")
    monkeypatch.setattr(nl, "site_logo", lambda url: f"{url}logo.png")
    monkeypatch.setattr(nl, "DKOL", tmp_path / "dkol")
    monkeypatch.setattr(nl, "DATA", tmp_path / "data")
    monkeypatch.setattr(nl, "STATE", tmp_path / "state.json")
    monkeypatch.setattr("sys.argv", ["newsletter.py"])
    return replies


def test_digital_kol_is_a_separate_email(setup):
    data = nl.collect(TODAY, {})
    page = nl.render("market", nl.select("market", data), TODAY)
    kol = nl.render("kol", nl.select("kol", data), TODAY)
    assert "<title>Stock Radar 2026-12-31｜S&amp;P 500 -0.90%</title>" in page
    assert "S&amp;P 500（SPY）" in page and "STZ" in page and "FAR" not in page
    assert "FOMO</p>" in page and "文章</a></h3>" in page
    assert "https://e.com/v" in page and "https://e.com/p" in page and "舊片" not in page
    assert "主張&lt;b&gt;" in page
    assert "https://e.com/logo.png" in page
    # 影片有縮圖，Podcast 沒有
    assert "/vi/v1/hq720" in page and "/vi/k1/hq720" in kol and "/vi/p1/" not in page
    assert all(x in page for x in ("文章主張", ">利率</b>", "機制說明", "風險一"))
    # 只放重點與結論，不抄章節；文章沒有操作建議就不列
    assert "觀望" in page and "章摘要" not in page and "作者這篇沒有給操作建議" not in page
    # digital_KOL：前幾名是卡片，其餘一句；Stock Radar 已有的影片不重複
    assert "K 結論" in kol and "片 v1" not in kol
    assert "片 k5" in kol and "/vi/k5/" not in kol
    assert "<title>Tech Talks 2026-12-31｜YC｜片 k1</title>" in kol and kol.count("Tech Talks") == 2
    assert not any(x in kol for x in ("S&amp;P", "STZ", "https://e.com/v", "文章主張"))
    assert "Tech Talks" not in page and "片 k" not in page
    assert "yt3.ggpht.com/k1=" in kol and "yt3.ggpht.com/v1=" in page


def test_failed_edition_retries_without_resending_the_other(setup, monkeypatch):
    names = []

    def flaky(html, name):
        names.append(name.removeprefix("2026-12-31-"))
        if len(names) == 1:
            raise subprocess.CalledProcessError(1, "rclone")

    monkeypatch.setattr(nl, "upload", flaky)
    # 固定「今天」，讓測試資料落在收錄範圍內
    monkeypatch.setattr(nl, "datetime", type("D", (), {
        "now": staticmethod(lambda tz: nl_now())}))
    assert [nl.main(), nl.main(), nl.main()] == [1, 0, 0]
    assert names == ["market.html", "kol.html", "market.html"]


def nl_now():
    from datetime import datetime
    return datetime(2026, 12, 31, 10, 30)


def test_no_repeat_of_session_or_notes(setup):
    state = {"session": "2026-12-30", "notes": ["https://e.com/a", "v1", "p1", "k1", "k2", "k3", "k4", "k5"], "since": "2026-12-30"}
    data = nl.collect(TODAY, state)
    assert not any(data[k] for _, keys in nl.EDITIONS.values() for k in keys)


def test_one_source_failing_keeps_the_rest(setup, monkeypatch):
    del setup["video-notes"]

    def api(path, base=""):
        if path not in setup:
            raise OSError
        return setup[path]

    monkeypatch.setattr(nl, "api", api)
    data = nl.collect(TODAY, {})
    assert data["videos"] == [] and data["podcasts"] and data["market"]
    setup.clear()
    with pytest.raises(RuntimeError):
        nl.collect(TODAY, {})


def test_daily_channel_only_keeps_todays_video(setup):
    def video(id_, day, done):
        return {"video_id": id_, "title": id_, "url": "https://e.com", "has_note": True,
                "channel": "視野環球財經", "date": day, "updated_at": done}

    def ids(*items):
        setup["video-notes"]["items"] = list(items)
        return [x["id"] for x in nl.collect(TODAY, {"since": "2026-12-28"})["videos"]]

    yesterday = video("old", "2026-12-30", "2026-12-30T02:26:00+00:00")
    # 台灣 12/31 早上整理好，上傳日期仍標 12/30
    today = video("new", "2026-12-30", "2026-12-31T00:09:00+00:00")
    assert ids(yesterday, today) == ["new"]
    assert ids(yesterday) == []
    # 舊片今天重做筆記，不算當天的
    assert ids(video("redo", "2026-12-28", "2026-12-31T01:00:00+00:00")) == []


def test_podcast_shows_its_channel_cover():
    note = {"title": "x", "channel": "股癌", "artwork": "https://img/cover.jpg"}
    assert "https://img/cover.jpg" in nl.media(note)
    assert "<img" not in nl.media({**note, "artwork": ""})


def test_site_logo_is_the_square_one_or_nothing(monkeypatch):
    import io
    square = "https://substackcdn.com/image/fetch/$s_!x!,w_400,h_400,c_fill/a.png"
    monkeypatch.setattr(nl, "urlopen", lambda *a, **k: io.BytesIO(f'<meta property="og:image" content="{square}"/>'.encode()))
    assert nl.site_logo("https://a.com/p/1") == square

    def down(*a, **k):
        raise OSError
    monkeypatch.setattr(nl, "urlopen", down)
    assert nl.site_logo("https://a.com/p/1") == ""


def test_stance_has_its_own_column():
    assert nl.stock_table([{"標的": "ORCL", "看法": "觀望", "理由": "慢"}]).count("<td") == 3


def test_unverified_numbers_only_when_shown():
    note = {"title": "x", "tldr": {"核心主張": "支撐 402 元"},
            "calls": [{"標的": "AVGO", "看法": "偏多", "理由": "轉強"}],
            "number_check": {"missing": [{"數字": "402"}, {"數字": "40"}]}}
    html = nl.media(note)
    assert "請自行核對的數字：402<" in html and "偏多" in html


def add_extra():
    folder = nl.DATA / "agent/newsletter"
    folder.mkdir(parents=True)
    news = {"title": "聯準會偏鷹", "url": "https://e.com/n", "original": "Fed hawkish",
            "source": "Reuters", "ticker": "宏觀"}
    (folder / f"{nl_now().date()}.json").write_text(json.dumps({
        "market_news": [news],
        "holding_news": [{**news, "title": "持股消息", "ticker": "HELD"}],
        "scan": {"universe": 595, "strong": [], "weak": [], "picks": [
            {"ticker": "AVAV", "company": "AVAV", "price": 128.67, "discount": 33, "eps_growth": 13,
             "reasons": ["強勢股拉回"]}]},
        "holdings": {
            "session": "2026-12-30", "total": 1000, "day": -10, "cash_pct": 50, "pnl": 20, "base": 980,
            "positions": [{"ticker": "HELD", "weight_pct": 50, "current_price": 5, "day_change_pct": -2, "return_pct": 4}],
            "themes": [], "warnings": [], "bellwether": [], "earnings": [], "articles": [],
            "flags": [{"level": "bear", "message": "↓ HELD 跌破支撐 $6（現價 $5，強度 ★★）"},
                      {"level": "bull", "message": "↑ HELD 接近支撐 $4 (距 5.0%，強度 ★)"}]},
    }), encoding="utf-8")


def test_email_includes_news_scan_and_holdings(setup, tmp_path, monkeypatch):
    add_extra()
    monkeypatch.setattr("sys.argv", ["newsletter.py", "--preview", str(tmp_path / "out")])
    nl.main()
    pages = {p.stem.rsplit("-", 1)[1]: p.read_text(encoding="utf-8") for p in (tmp_path / "out").iterdir()}
    assert set(pages) == {"market", "kol"}
    page = pages["market"]
    assert not any(x in pages["kol"] for x in ("HELD", "總值", "聯準會偏鷹"))  # 持股只在主信
    assert '<a href="https://e.com/n"' in page and ">聯準會偏鷹</a>" in page
    assert "AVAV" in page and "持股消息" in page and "跌破支撐 $6" in page
    assert "接近支撐 $4" not in page


def test_long_email_shrinks_later_notes(setup, monkeypatch):
    data = nl.collect(TODAY, {})
    kol = nl.select("kol", data)
    full = nl.render("kol", kol, TODAY)
    monkeypatch.setattr(nl, "MAX_BYTES", len(full.encode()) - 1)
    short = nl.render("kol", kol, TODAY)
    assert len(short.encode()) < len(full.encode())
    assert all(f"片 k{n}" in short for n in (1, 2, 3, 4, 5)) and "/vi/k1/" in short and "/vi/k4/" not in short
    monkeypatch.setattr(nl, "MAX_BYTES", 1)
    data["articles"] *= 2
    assert "文章主張" in nl.render("market", nl.select("market", data), TODAY)


def test_split_points_keeps_brackets_together():
    assert nl.split_points("甲乙丙丁戊己庚辛（一；二）。壬癸子丑寅卯辰巳；短") == ["甲乙丙丁戊己庚辛（一；二）", "壬癸子丑寅卯辰巳；短"]


def test_split_points_breaks_long_dashes():
    long = "這是一段超過十二個字的前半句說明——這是一段也超過十二個字的後半句說明"
    assert nl.split_points(long) == long.split("——")
    assert nl.split_points("短句——也短") == ["短句——也短"]


def test_simplified_detection():
    from scripts.newsletter_data import simplified
    assert simplified("聯準會升息，晶片與駭客") == ""
    assert simplified("加息预期") == "预"


def test_news_numbers_must_match_the_source(monkeypatch):
    from scripts import newsletter_data as nd
    from src.analysis import note_check
    pool = [{"idx": 1, "title": "SK Hynix to buy $6.9 billion tools", "bucket": "科技", "source": "R", "url": "u"},
            {"idx": 2, "title": "ASE buys NT$300,750 Thousand site", "bucket": "ASX", "source": "G", "url": "u"}]
    monkeypatch.setattr(note_check, "ask", lambda *args: {"items": [
        {"title": "SK Hynix 採購 69 億美元設備", "refs": [1]}, {"title": "日月光花 30.08 億元", "refs": [2]},
        {"title": "Google 也買 SK Hynix 設備", "refs": [1]}, {"title": "沒有出處", "refs": [9]}]})
    result = nd.curate("", pool)
    assert [x["title"] for x in result] == ["SK Hynix 採購 69 億美元設備", pool[1]["title"], pool[0]["title"]]


def test_summary_must_come_from_the_article(monkeypatch):
    from scripts import newsletter_data as nd
    from src.analysis import note_check
    item = {"original": "Alphabet reports hack", "lead": "Within four days", "source": "CNBC", "url": "u"}
    monkeypatch.setattr(nd, "body_of", lambda x: "Alphabet filed with the SEC. Loss was $6.9 billion.")
    replies = iter(["Microsoft 損失 69 億美元", "Alphabet 4 天內向 SEC 通報，損失 69 億美元"])
    monkeypatch.setattr(note_check, "ask", lambda *args: {"title": "Alphabet 通報駭客事件", "points": [next(replies)]})
    assert nd.summarize(item)["points"][0].startswith("Alphabet 4 天內")
    monkeypatch.setattr(note_check, "ask", lambda *args: {"title": "通報", "points": ["損失 99 億美元"]})
    assert "points" not in nd.summarize(item)


def test_article_keeps_data_charts_and_implications():
    page = nl.article({"title": "文", "url": "https://e.com", "tldr": "- **核心主張**：主張\n- **重要數字**：\n  - 毛利 40%",
                       "content": "![營收 10 億、年增 20%](https://img/a.png)\n![SPX 日K線 7000 點 1%](https://img/k.png)\n"
                                  "![原文圖表](https://img/b.png)\n\n> 💡 **投資含義**\n> 看現金流。\n"})
    assert "https://img/a.png" in page and "k.png" not in page and "b.png" not in page
    assert "看現金流" in page and "毛利 40%" in page


def test_month_names_count_as_numbers():
    from scripts.newsletter_data import unsupported
    assert unsupported("Fed 12 月紀要", ["Federal Reserve December minutes"]) == []
    assert unsupported("反彈 hopes 消退", ["hopes fade"]) == ["hopes"]
    assert unsupported("Fed 11 月紀要", ["Federal Reserve December minutes"]) == ["11"]


def test_article_with_one_mechanism_adds_chapters():
    page = nl.article({"title": "文", "url": "https://e.com", "tldr": "- **關鍵機制**：A → B\n- **重要數字**：營收 1 億；毛利 2 億",
                       "content": "## TL;DR\n- x\n\n## 一、規格畫線\n\n- **問題情境**：怎麼管\n- **禁止級**：全部不能賣。\n\n## 二、操作建議\n\n- 不重複\n"})
    assert "規格畫線" in page and "全部不能賣" in page and "不重複" not in page
    assert page.count("•") == 4 and "怎麼管" not in page


def test_common_simplified_characters_are_converted():
    from scripts.newsletter_data import TO_TRADITIONAL, polish, simplified
    assert polish("进一步加息，不确定") == "進一步升息，不確定"
    assert simplified("".join(map(chr, TO_TRADITIONAL.values()))) == ""


def test_amounts_must_keep_their_scale():
    from scripts.newsletter_data import unsupported
    source = ["ASE NT$300,750 Thousand; Hynix $6.9 billion; Oracle up to $15.7 billion; 1,200 workers"]
    assert unsupported("3.0075 億、69 億、157 億", source) == []
    assert unsupported("30.075 億", source) == ["30.075億"]
