"""投資筆記查證的離線測試：數字解析、程式比對、檢驗工具、補充內容的把關。"""
import json

import pytest

from src.analysis import note_check as nc


def pack(**table):
    p = nc.Pack("PAYS")
    p.table = {tuple(k.split("@")): v for k, v in table.items()}
    p.periods = {"Q:2026-09-30": "2026-09 結束的單季（最近一季）", "FY0": "本會計年度（分析師預估）"}
    return p


def claim(value, metric="net_income", mode="value", period="Q:2026-09-30"):
    return {"quote": value, "value": value, "topic": "x", "metric": metric, "mode": mode, "period": period,
            "_v": nc.parse_value(value)}


@pytest.mark.parametrize("text,low,high", [
    ("674 萬美元", 6.74e6, 6.74e6), ("2.02 億美元", 2.02e8, 2.02e8), ("1,662 萬", 1.662e7, 1.662e7),
    ("2300~2400 萬美元", 2.3e7, 2.4e7), ("23.8%", 23.8, 23.8), ("$3.08", 3.08, 3.08), ("748～758 億", 7.48e10, 7.58e10),
])
def test_parse_value(text, low, high):
    v = nc.parse_value(text)
    assert v["low"] == pytest.approx(low) and v["high"] == pytest.approx(high)


def test_judge_matches_rounding_but_flags_wrong_numbers():
    p = pack(**{"net_income@Q:2026-09-30": (6_735_694.0, "money")})
    assert nc.judge(p, claim("674 萬美元"), "2026-12-22")["verdict"] == "match"
    assert nc.judge(p, claim("700 萬美元"), "2026-12-22")["verdict"] == "close"
    assert nc.judge(p, claim("6740 萬美元"), "2026-12-22")["verdict"] == "mismatch"       # 差 10 倍要抓到


def test_judge_yoy_in_times_and_unit_mixups():
    p = pack(**{"net_income.yoy_pct@Q:2026-09-30": (204.1, "pct"), "net_income@Q:2026-09-30": (6.7e6, "money")})
    assert nc.judge(p, claim("2 倍", mode="yoy_pct"), "2026-12-22")["verdict"] == "match"
    assert nc.judge(p, claim("23.8%"), "2026-12-22")["verdict"] == "unverified"           # 百分比對到金額欄位＝欄位錯了
    assert nc.judge(p, claim("160 億台幣"), "2026-12-22")["verdict"] == "unverified"
    assert nc.judge(p, claim("1662 萬美元", metric="none"), "2026-12-22")["verdict"] == "unverified"


def test_guidance_implies_last_quarter():
    p = pack(**{"net_income@YTD": (18_930_000.0, "money"), "net_income@Q:2026-09-30": (6_740_000.0, "money")})
    p.fy_done = 3
    nc.judge(p, claim("2300~2400 萬美元", period="FY0"), "2026-12-22")
    assert "第四季隱含 407.0 萬美元～507.0 萬美元" in p.facts[0]["text"]


def test_findings_with_untraceable_numbers_are_dropped():
    src = {"F1": "分析師平均目標價 14.81，比現價低 3.7%", "F2": "最近一季營收年增 46.5%"}
    raw = {"summary": "目標價 99 元", "findings": [
        {"type": "存疑", "text": "目標價 14.81 低於現價（F1）", "refs": ["F1"]},
        {"type": "補充", "text": "營收年增 46.5%", "refs": ["F1"]},              # 出處標錯 → 補上 F2
        {"type": "支持", "text": "明年會漲 80%", "refs": ["F1"]},                # 查無此數
        {"type": "支持", "text": "沒有出處的話", "refs": []}]}
    summary, kept, dropped = nc.guard_findings(raw, src)
    assert summary == "" and len(dropped) == 2
    assert kept[0]["text"] == "目標價 14.81 低於現價" and "F2" in kept[1]["refs"]


def test_missing_refs_are_filled_by_the_fact_covering_most_numbers():
    src = {"F1": "營收 4 億", "F2": "毛利 2 億", "F3": "過去 4 年上漲 2 次、中位數 -1.3%"}
    _, kept, _ = nc.guard_findings({"findings": [{"type": "存疑", "text": "過去 4 年上漲 2 次、中位數 -1.3%", "refs": []}]}, src)
    assert kept[0]["refs"] == ["F3"]


def test_seasonality_handles_year_wrap_and_unfinished_year():
    days = [f"{y}-{m:02d}-{d:02d}" for y in (2023, 2024, 2025) for m in range(1, 13) for d in (1, 15, 28)]
    closes = [(d, 110.0 if d[5:7] == "01" else 100.0) for d in days]
    r = nc.seasonality(closes, [(d, 100.0) for d in days], "12-28", "01-15")
    assert [x["year"] for x in r] == [2023, 2024]
    assert r[0]["excess"] == pytest.approx(10)


def test_level_status_for_long_and_short():
    lv = nc.level_status({"side": "long", "entry": 16.55, "stop": 14.9, "targets": [18]}, 15.38, [("2026-12-22", 14.95, 17.04)])
    assert lv["vs_entry_pct"] == -7.1 and not lv["stop_hit"] and not lv["targets"][0]["hit"]
    assert nc.level_status({"side": "long", "entry": 16.55, "stop": 14.9, "targets": []}, 15.4, [("2026-12-22", 14.85, 17.04)])["stop_hit_on"] == "2026-12-22"
    assert nc.level_status({"side": "short", "entry": 80, "stop": 90, "targets": [60]}, 95, [])["stop_hit"]
    short = nc.level_status({"side": "short", "entry": 80, "stop": 90, "targets": [60]}, 70, [("2026-12-22", 59, 81)])
    assert not short["stop_hit"] and short["targets"][0]["hit_on"] == "2026-12-22"


def test_tickers_from_embedded_frontmatter_ranked_by_mentions():
    item = {"title": "ORCL 財報", "tickers": [], "content": "---\nstocks:\n  - CRWV\n  - ORCL\n  - TSLA\n---\nORCL ORCL CRWV"}
    assert nc.note_tickers(item)[:2] == ["ORCL", "CRWV"]


def test_check_is_ignored_after_note_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "CHECK_DIR", tmp_path)
    item = {"url": "u", "content": "a"}
    nc.check_path("u").write_text(json.dumps({"content_hash": nc.content_hash(item), "tickers": []}))
    assert nc.load_check(item) is not None
    assert nc.load_check({**item, "content": "b"}) is None


def test_stale_quarter_is_detected():
    q = ["2026-08-31", "2026-05-31", "2026-02-28", "2025-11-30"]
    rev = dict(zip(q, (54.2, 41.5, 23.9, 13.6)))
    assert nc.quarter_is_stale(q, rev, 23.9)            # 下一季是 2027-02 → 2026-11 已公布但這裡沒有
    assert not nc.quarter_is_stale(q, rev, 13.6)        # 下一季就是 2026-11
    assert not nc.quarter_is_stale(q, rev, None)


def test_queue_timeout_waits_for_the_same_job_instead_of_resubmitting(monkeypatch):
    posts, states = [], iter(["queued", "running", "completed"])

    class Resp:
        def __init__(self, data=None, lines=()):
            self._d, self._l = data, lines
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def raise_for_status(self): pass
        def iter_lines(self): return iter(self._l)
        def json(self): return self._d

    def post(url, **kw):
        posts.append(url)
        return Resp(lines=[b'data: {"error": {"code": "timeout", "job_id": "j1", "message": "timed out"}}', b"data: [DONE]"])

    monkeypatch.setattr(nc.requests, "post", post)
    monkeypatch.setattr(nc.requests, "get", lambda url, **kw: Resp({"id": "j1", "status": next(states), "result": {"text": '{"ok": 1}'}}))
    monkeypatch.setattr(nc.time, "sleep", lambda s: None)
    assert nc.ask("s", "u", 10) == {"ok": 1}
    assert len(posts) == 1


# ── 第一次實跑抓到的錯，每個留一條 ──────────────────────────────────────────

def test_price_is_compared_with_the_close_when_the_note_was_written():
    p = pack(**{"price@NOW": (15.385, "price")})
    p.closes = [("2026-12-18", 14.94), ("2026-12-21", 16.55), ("2026-12-22", 15.385)]
    c = nc.judge(p, claim("16.55 美元", metric="price", period="NOW"), "2026-12-22")
    assert c["verdict"] == "match" and "12/21" in c["actual"]
    assert nc.judge(p, claim("20 美元", metric="price", period="NOW"), "2026-12-22")["verdict"] == "unverified"


def test_same_number_in_yi_and_billion_is_a_unit_conflict_not_the_authors_error():
    body = "圖：折舊26億美元 vs 資本支出 132 億美元。當季折舊 $26B，營收 $63.6B，資本支出 $132B"
    assert nc.unit_conflicts(body) == {"26", "132"}
    p = pack(**{"revenue@Q:2026-09-30": (1.0, "money")})
    assert nc.judge(p, claim("$132B", metric="revenue"), "2026-12-22", {"26", "132"})["verdict"] == "unit"


def test_newest_quarter_is_derived_from_trailing_totals():
    rev = {"2026-08-31": 542.29, "2026-05-31": 414.56, "2026-02-28": 238.60, "2025-11-30": 136.43}
    ts = nc.datetime(2026, 12, 3, tzinfo=nc.timezone.utc).timestamp()
    info = {"mostRecentQuarter": ts, "totalRevenue": 1831.58, "revenueGrowth": 3.663}
    end, got = nc.derive_latest_quarter({"revenue": rev}, info)
    assert end == "2026-12-03" and got["revenue"] == pytest.approx(636.13)
    assert nc.derive_latest_quarter({"revenue": rev}, {**info, "revenueGrowth": 0.5}) is None      # 核對不起來就放棄
    old = nc.datetime(2026, 8, 31, tzinfo=nc.timezone.utc).timestamp()
    assert nc.derive_latest_quarter({"revenue": rev}, {**info, "mostRecentQuarter": old}) is None


@pytest.mark.parametrize("end,yends,ahead,label", [
    ("2026-12-03", ["2026-08-31"], 0, "FY27 Q1"), ("2026-08-31", ["2026-08-31"], 0, "FY26 Q4"),
    ("2026-12-03", ["2026-08-31"], 1, "FY27 Q2"), ("2026-10-25", ["2026-01-31"], 0, "FY27 Q3"),
    ("2026-09-30", ["2025-12-31"], 0, "FY26 Q3"), ("2026-09-30", ["2025-12-31"], 2, "FY27 Q1")])
def test_fiscal_label(end, yends, ahead, label):
    assert nc.fiscal_label(end, yends, ahead) == label


def test_guard_ignores_dates_accepts_rounding_and_drops_author_never_mentioned():
    index = {k: nc._numbers(v) for k, v in {"F1": "市值 8750.31 億美元", "F2": "現價 773.91，本益比 4.3 倍"}.items()}
    assert nc.guard_text("2026 Q3 之後，市值約 8750 億美元", ["F1"], index)[2] == []
    assert nc.guard_text("本益比 4 倍", ["F2"], index)[2] == ["4"]
    assert nc.guard_text("作者未提及估值極低：本益比 4.3 倍", ["F2"], index)[0] == "估值極低：本益比 4.3 倍"


def test_verify_rewrites_or_drops_what_the_data_does_not_support(monkeypatch):
    src = {"F1": "現價 15.38，分析師平均目標價 14.81"}
    f = [{"type": "補充", "text": "現價低於目標價 14.81", "refs": ["F1"]}, {"type": "存疑", "text": "目標價 14.81 真實性存疑", "refs": ["F1"]}]
    monkeypatch.setattr(nc, "ask", lambda *a: [{"n": 0, "ok": False, "fix": "現價 15.38 高於平均目標價 14.81"},
                                               {"n": 1, "ok": False, "fix": "現價 15.38 高於平均目標價 99"}, {"n": 2, "ok": False, "fix": ""}])
    summary, kept, notes = nc.verify("現價低於目標價", f, src)
    assert summary == "現價 15.38 高於平均目標價 14.81" and kept == [] and len(notes) == 3


def test_numbers_we_found_are_not_attributed_to_the_author():
    said = nc._numbers("營收年增 920 萬美元，毛利率 87%")
    assert nc.fix_attribution("作者強調營收年增46.5%的高成長，但預估僅成長12.7%", said) == "營收年增46.5%的高成長，但預估僅成長12.7%"
    assert nc.fix_attribution("作者認為毛利率 87% 是天花板", said).startswith("作者認為")


def test_english_headline_amounts_count_as_source():
    kept = nc.guard_findings({"findings": [{"type": "支持", "text": "7 個交易日回購約 190 億美元", "refs": ["F1", "F2"]}]},
                             {"F1": "Micron Bought About $19 Billion of Its Own Stock", "F2": "過去 7 天"})[1]
    assert len(kept) == 1


def test_low_point_falls_back_to_52_week_low_only_when_it_matches():
    p = pack(**{"low_52w@NOW": (3.08, "price")})
    low = {**claim("3.08 美元", metric="none", period="none"), "quote": "3 月 19 日最低點 3.08 美元"}
    assert nc.judge(p, low, "2026-12-22")["verdict"] == "match"
    other = {**claim("5 美元", metric="none", period="none"), "quote": "2024 年最低點 5 美元"}
    assert nc.judge(p, other, "2026-12-22")["verdict"] == "unverified"


def test_adjusted_eps_confirms_but_never_contradicts():
    p = pack(**{"eps@Q:2026-09-30": (39.93, "price")})
    p.soft.add(("eps", "Q:2026-09-30"))
    assert nc.judge(p, claim("39.93 美元", metric="eps"), "2026-12-22")["verdict"] == "match"
    assert nc.judge(p, claim("41.6 美元", metric="eps"), "2026-12-22")["verdict"] in ("close", "unverified")
    assert nc.judge(p, claim("50 美元", metric="eps"), "2026-12-22")["verdict"] == "unverified"


@pytest.mark.parametrize("wrong,right", [
    ("現價已跌至 15.38 美元，且低於分析師平均目標價 14.81 美元僅 3.7%（目標價低於現價）", "現價已跌至 15.38 美元，且高於分析師平均目標價 14.81 美元僅 3.7%（目標價低於現價）"),
    ("股價已回調至分析師目標價下方", "股價已回調至分析師目標價上方"),
    ("分析師平均目標價僅 14.81 美元，低於現價", "分析師平均目標價僅 14.81 美元，低於現價"),
    ("平均目標價 14.81 高於現價", "平均目標價 14.81 低於現價")])
def test_price_versus_target_direction_is_corrected(wrong, right):
    assert nc.fix_direction(wrong, 15.38, 14.81) == right
    assert nc.fix_direction("現價低於平均目標價 1298.69", 773.9, 1298.69) == "現價低於平均目標價 1298.69"


def test_author_never_mentioned_leaves_no_fragment():
    index = {"F1": {"549.5"}}
    assert nc.guard_text("作者未提及的風險：租賃負債 549.5 萬美元", ["F1"], index)[0] == "租賃負債 549.5 萬美元"
    assert nc.guard_text("作者未提及租賃負債 549.5 萬美元", ["F1"], index)[0] == "租賃負債 549.5 萬美元"


def test_claim_matched_to_the_wrong_quarter_is_rescued():
    p = pack(**{"revenue@Q:2026-11-30": (22.089e9, "money"), "revenue@Q:2025-11-30": (16.058e9, "money")})
    p.periods = {"Q:2026-11-30": "FY27 Q2，2026-11-30 結束的單季", "Q:2025-11-30": "FY26 Q2，2025-11-30 結束的單季"}
    c = nc.judge(p, {**claim("221 億美元", metric="revenue", period="Q:2025-11-30"), "topic": "FY26 Q2 營收"}, "2026-12-15")
    assert c["verdict"] == "match" and c["topic"] == "FY27 Q2 營收"
    assert nc.judge(p, claim("300 億美元", metric="revenue", period="Q:2025-11-30"), "2026-12-15")["verdict"] == "mismatch"


def test_market_cap_never_counts_against_the_author():
    p = pack(**{"market_cap@NOW": (29.435e9, "money")})
    assert nc.judge(p, claim("250 億美元", metric="market_cap", period="NOW"), "2026-12-15")["verdict"] == "unverified"


def test_direction_fix_leaves_lowest_target_alone():
    text = "現價 118.06 高於分析師最低目標價 100"
    assert nc.fix_direction(text, 118.06, 204.25) == text


class YFRateLimitError(Exception):
    pass


class LimitedTicker:
    def __init__(self, *_):
        pass

    def __getattr__(self, _):
        raise YFRateLimitError("Too Many Requests")


def limited(*_, **__):
    raise YFRateLimitError("Too Many Requests")


def test_rate_limit_keeps_the_previous_check(monkeypatch, tmp_path):
    import yfinance
    monkeypatch.setattr(yfinance, "Ticker", LimitedTicker)
    monkeypatch.setattr(nc, "get_daily", limited)
    monkeypatch.setattr(nc, "CHECK_DIR", tmp_path)
    item = {"url": "https://x/p/1", "content": "PAYS 營收 1 億", "tickers": ["PAYS"]}
    nc.check_path(item["url"]).write_text("old")
    with pytest.raises(nc.SourceDown):
        nc.check_note(item, "2026-12-22")
    assert nc.check_path(item["url"]).read_text() == "old"


def test_prices_fall_back_to_the_saved_file(monkeypatch, tmp_path):
    import os

    from fastapi import HTTPException

    from backend.app.routers import finance_digest as fd
    monkeypatch.setattr(fd, "get_daily", limited)
    monkeypatch.setattr(fd, "PRICE_DIR", tmp_path)
    with pytest.raises(HTTPException) as e:
        fd.note_prices("PAYS")
    assert e.value.status_code == 502
    (tmp_path / "PAYS.json").write_text('{"ticker": "PAYS", "bars": [1]}')
    os.utime(tmp_path / "PAYS.json", (0, 0))
    assert fd.note_prices("pays")["bars"] == [1]


def test_daily_bars_use_the_live_price_until_the_day_settles(monkeypatch):
    from src import quotes
    seen = {}

    class R:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"chart": {"result": [{"meta": {"regularMarketPrice": 12.0, "exchangeTimezoneName": "America/New_York", "currency": "USD"},
                    "timestamp": [1797863400, 1797949800],
                    "indicators": {"quote": [{"open": [9, 10], "high": [11, 11], "low": [8, 9], "close": [10, None], "volume": [5, 6]}],
                                   "adjclose": [{"adjclose": [9.5, None]}]}}]}}
    monkeypatch.setattr(quotes.requests, "get", lambda url, **_: seen.update(url=url) or R())
    d = quotes.get_daily("BRK.B")
    assert seen["url"].endswith("/BRK-B") and d["ticker"] == "BRK.B"
    assert [(b["time"], b["close"], b["high"]) for b in d["bars"]] == [("2026-12-21", 10, 11), ("2026-12-22", 12.0, 12.0)]
    assert d["adjusted"] == [9.5, 12.0]


NOTE = """短線做多，現價 16.55 美元進場；18 美元以上賣 1/3；收盤跌破 14.9 美元停損。
目標看 $150-$170；若擔心產業退潮，下方支撐 $50-$58。
| 標的 | 進場 | 停損 |
|---|---|---|
| SPX | 1343 | 1,310 |
"""


@pytest.mark.parametrize("price,kind,found", [
    (16.55, "entry", True), (18, "targets", True), (14.9, "stop", True), (170, "targets", True), (1310, "stop", True),
    (50, "stop", False), (150, "stop", False), (4.9, "stop", False)])
def test_only_prices_the_author_would_trade_at_count(price, kind, found):
    assert bool(nc._said_as(NOTE, price, kind)) is found


def test_total_value_is_not_a_target():
    assert not nc._said_as("目標看兩年後總價值達 $950$（含現金與殘值）。", 950, "targets")


def test_stop_on_close_ignores_the_intraday_low():
    assert "收盤" in nc._said_as(NOTE, 14.9, "stop")
    lv = {"side": "long", "entry": 16.55, "stop": 14.9, "targets": [], "on_close": True}
    assert not nc.level_status(lv, 15.38, [("2026-12-22", 15.38, 15.38)])["stop_hit"]


def test_forward_pe_uses_the_price_when_the_note_was_written():
    p = pack(**{"eps@FY0": (17.59, "price"), "eps@FY1": (19.3, "price")})
    p.price, p.closes, p.raw_closes = 444.89, [("2026-12-15", 410.68), ("2026-12-22", 444.89)], [("2026-12-15", 410.68)]
    c = nc.judge(p, claim("23倍", metric="pe_forward", period="FY0"), "2026-12-15")
    assert c["verdict"] == "match" and "發文時股價" in c["actual"]
    assert nc.judge(p, claim("60倍", metric="pe_forward", period="FY0"), "2026-12-15")["verdict"] == "unverified"


def test_total_debt_never_counts_against_the_author():
    p = pack(**{"debt@Q:2026-09-30": (66.219e9, "money")})
    assert nc.judge(p, claim("469 億美元", metric="debt", period="Q:2026-09-30"), "2026-12-14")["verdict"] == "unverified"


def test_one_number_belongs_to_one_company():
    c = lambda v: {"value": "469 億美元", "quote": "總負債高達 469 億美元", "verdict": v}      # noqa: E731
    a = {"CRWV": [c("unverified")], "IREN": [c("mismatch")]}
    nc.one_owner(a)
    assert len(a["CRWV"]) == 1 and not a["IREN"]
    b = {"CRWV": [c("mismatch")], "IREN": [c("match")]}
    nc.one_owner(b)
    assert not b["CRWV"] and len(b["IREN"]) == 1


def test_wrong_trend_is_removed():
    p = pack(**{"operating_cash_flow.yoy_pct@Q:2026-09-30": (12.0, "pct"), "free_cash_flow.yoy_pct@Q:2026-09-30": (9.5, "pct"),
                "net_income.yoy_pct@Q:2026-09-30": (-20.0, "pct")})
    p.periods = {"Q:2026-09-30": "FY26 Q3"}
    assert nc.fix_trend("股價超過目標價，估值極高且現金流轉弱，需審慎評估。", p) == "股價超過目標價，估值極高，需審慎評估。"
    assert nc.fix_trend("淨利與現金流轉弱。", p) == "淨利轉弱。"


@pytest.mark.parametrize("raw,clean", [
    ("但 F5 顯示 FY26 Q3 淨利年增 -24.3%，低於 F26 同業中位", "但資料顯示 FY26 Q3 淨利年減 24.3%，低於同業中位"),
    ("作者預測稀釋規模 40 億美元缺乏資料支持，且IREN近期營收年增-5.0%。", "IREN近期營收年減 5.0%。")])
def test_text_is_tidied(raw, clean):
    assert nc.guard_text(raw, [], {"F5": {"24.3", "5"}, "F26": {"40", "5.0"}})[0] == clean


def test_billion_is_not_copied_as_yi():
    src = {"F30": "[新聞] Micron Bought About $19 Billion of Its Own Stock", "F1": "[財報] 營收 636.13 億美元"}
    assert nc.fix_billion("回購19億美元得到證實，營收 636.13 億美元", src) == "回購190 億美元得到證實，營收 636.13 億美元"
    assert nc.fix_billion("營收 19 億", {**src, "F2": "[財報] 營收 19 億美元"}) == "營收 19 億"


def test_debt_matches_with_or_without_leases():
    p = pack(**{"debt@Q:2026-09-30": (66.219e9, "money"), "borrowings@Q:2026-09-30": (46.873e9, "money")})
    p.periods = {"Q:2026-09-30": "FY26 Q3"}
    c = nc.judge(p, claim("469 億美元", metric="debt", period="Q:2026-09-30"), "2026-12-14")
    assert c["verdict"] == "match" and c["metric"] == "borrowings" and "468" in c["actual"]


def test_peer_direction_and_missing_pe():
    p = pack(**{"pe_fy0@NOW": (30.0, "x")})
    p.extra["peers"] = {"fwd_pe": 20.0}
    assert nc.fix_peers("估值顯著低於同業，需留意", p) == "估值顯著高於同業，需留意"
    assert nc.fix_peers("現金流缺口擴大，估值雖低於同業但負債沉重", pack()) == "現金流缺口擴大，負債沉重"


@pytest.mark.parametrize("raw,clean", [
    ("筆記強調內部權力重組，但未提及 FY26 Q3 淨利年減 24.3%。", "FY26 Q3 淨利年減 24.3%。"),
    ("估值風險，但現價392.16美元是預估盈餘的227倍", "現價392.16美元是預估盈餘的227倍"),
    ("作者建議短線做多，但分析師目標價低於現價", "作者建議短線做多，但分析師目標價低於現價")])
def test_claims_about_omission_are_removed(raw, clean):
    assert nc.tidy(raw) == clean


def test_only_code_may_say_the_author_got_a_number_wrong(monkeypatch):
    monkeypatch.setattr(nc, "ask", lambda *_: [{"n": 1, "rel": "反駁"}, {"n": 2, "rel": "無關"}, {"n": 3, "rel": "支持"}])
    f = lambda t, kind="存疑", refs=("F1",): {"type": kind, "text": t, "refs": list(refs)}      # noqa: E731
    out = nc.fair_to_author([
        f("作者假設軟體獲利 220 億，但實際淨利僅 46.92 億且年減 23.5%"),
        f("作者將毛利率87%視為天花板，但去年同期僅56.0%"),
        f("作者以 16.55 美元進場，但分析師目標價 14.81 美元"),
        f("筆記宣稱資本效率高，但最新營業利益率為 -7.3%"),
        f("作者提到負乖離過大，但現價高於20日均線 10.4%", refs=("F9",)),
        f("作者稱 AKAM 效率較低，但自由現金流已轉負")],
        [{"value": "220 億", "verdict": "unverified"}], [{"entry": 16.55, "stop": None, "targets": []}], {"F1": "財報", "F9": "技術"}, True)
    assert [x["text"] for x in out] == ["淨利僅 46.92 億且年減 23.5%", "作者以 16.55 美元進場，但分析師目標價 14.81 美元",
                                        "最新營業利益率為 -7.3%", "現價高於20日均線 10.4%", "作者稱 AKAM 效率較低，自由現金流已轉負"]
    assert [x["type"] for x in out] == ["補充", "存疑", "補充", "補充", "支持"]


@pytest.mark.parametrize("raw,clean,summary", [
    ("現價對應預估盈餘22.9倍，低於大科技同業中位數21.6倍（註：此處矛盾），且目標價較高", "現價對應預估盈餘22.9倍，高於大科技同業中位數21.6倍，且目標價較高", False),
    ("現價是預估盈餘 8.1 倍，遠低於半導體同業中位數 18.3 倍", "現價是預估盈餘 8.1 倍，遠低於半導體同業中位數 18.3 倍", False),
    ("RSI達69顯示技術面超買。", "RSI達69顯示技術面接近超買。", False),
    ("具體離職人數與影響程度未在資料中量化。", "", False),
    ("的估值錨點：以五年中位本益比計算合理價約 265.93 美元", "估值錨點：以五年中位本益比計算合理價約 265.93 美元", False),
    ("NET估值極高，與筆記宣稱的「資本效率」存在落差，需謹慎評估。", "NET估值極高，需謹慎評估。", True),
    ("營收數據屬實，但股價已大幅高於筆記估值區間，且市場預期成長強勁。", "營收數據屬實，且市場預期成長強勁。", True),
    ("財報數據獲證實，但資料中未提供回購規模相關數據。", "財報數據獲證實。", True)])
def test_polish(raw, clean, summary):
    assert nc.polish(raw, [{"text": "RSI 69，20 日均線 1"}], summary) == clean


def test_warnings_go_first():
    out = nc.mark_cautions([{"type": "支持", "text": "數字對得上"}, {"type": "補充", "text": "預估本益比 29.9 倍"}, {"type": "補充", "text": "第四季成長動能可能放緩"}])
    assert [(f["type"], f["text"][:3]) for f in out] == [("存疑", "第四季"), ("補充", "預估本"), ("支持", "數字對")]


def test_place_findings_anchors_only_to_body_lines(monkeypatch):
    body = "## TL;DR\n摘要\n## 一、公司\n![圖](https://example.org)\n- **現金流**：下滑\n## 附：速查\n資料"
    fs = [{"text": s} for s in ("現金流", "目標價", "其他", "異常")]
    def answer(system, prompt, limit):
        assert "摘要" not in prompt and "速查" not in prompt and "example.org" not in prompt
        assert "1 - **現金流**：下滑" in prompt
        return {"1": 1, "2": 0, "3": 2, "4": True}
    monkeypatch.setattr(nc, "ask", answer)
    nc.place_findings(body, [{"ticker": "MSI", "findings": fs}])
    assert [f.get("anchor") for f in fs] == ["- **現金流**：下滑", None, None, None]


def test_place_findings_model_failure_preserves_appendix(monkeypatch):
    def fail(*args):
        raise RuntimeError("offline")
    monkeypatch.setattr(nc, "ask", fail)
    fs = [{"text": "補充", "refs": ["F1"]}]
    nc.place_findings("## 一、公司\n獲利", [{"ticker": "BB", "findings": fs}])
    assert fs == [{"text": "補充", "refs": ["F1"]}]


def test_surprises_without_actuals():
    """剛上市的公司 Yahoo 只給預估、沒有 epsActual 欄，不能讓整篇查證失敗。"""
    pd = pytest.importorskip("pandas")
    p = nc.Pack("ANT")
    nc._load_surprises(p, pd.DataFrame({"epsEstimate": [1.16]}, index=["2026-09-30"]))
    assert "surprises" not in p.extra


def test_place_findings_retries_unplaced_company_only(monkeypatch):
    replies = iter([{"1": 1, "2": 0}, {"1": 2}])
    monkeypatch.setattr(nc, "ask", lambda *_: next(replies))
    stocks = [{"ticker": t, "findings": [{"text": t}]} for t in ["AMD", "ASML"]]
    nc.place_findings("## 一、分析\n- AMD 獲利\n- ASML 銷售", stocks)
    assert [t["findings"][0]["anchor"] for t in stocks] == ["- AMD 獲利", "- ASML 銷售"]
