"""src/intraday 的純邏輯（不打網路、不叫 claude）。"""
import pytest

from src.intraday.agent import _parse, format_push
from src.intraday.market import _crossings
from src.intraday.news import classify


@pytest.mark.parametrize("title,ticker,company,sev", [
    ("Tesla (TSLA) Forms Special Committee To Review Possible All Stock Merger", "TSLA", "Tesla Inc", "high"),
    ("European tech shares fall as Nvidia board weighs ousting Jensen Huang", "NVDA", "NVIDIA Corp", "high"),
    ("Eli Lilly Just Raised Its 2026 Sales Forecast to as Much as $92 Billion", "LLY", "Eli Lilly", "high"),
    ("Micron beats estimates as HBM demand soars, guides above consensus", "MU", "Micron Technology", "high"),
    # 被順帶提到的公司不是主詞
    ("Nvidia Turmoil Lifts AMD, Broadcom on Bets for Business Gains", "AMD", "Advanced Micro Devices", "medium"),
    ("Hims & Hers Climbs 6% Despite Five States Joining FTC Suit; Eli Lilly Dips", "LLY", "Eli Lilly", "medium"),
    # 財報前瞻、名人看法、清單文不是事件
    ("Applied Materials fiscal Q4 2026 earnings preview: what to watch for", "AMAT", "Applied Materials", "low"),
    ("Michael Burry Says Nvidia Earnings Will Be Great", "NVDA", "NVIDIA Corp", "low"),
    ("AMZN Stock Is 1 of 3 Stocks to Buy Now", "AMZN", "Amazon.com", "low"),
])
def test_classify(title, ticker, company, sev):
    assert classify(title, ticker, company)[0] == sev


def test_crossing_only_when_new():
    m = {"trigger_price": 26.0, "direction": "below", "stop": 26.0, "action": "stop_loss"}
    # 收盤時就已經在停損下面：晨報已知，不是新事件
    assert _crossings(17.26, 17.30, m) == []
    # 收盤在上面、盤中跌破：新事件（觸發 + 停損各一）
    kinds = {x["kind"] for x in _crossings(25.5, 27.0, m)}
    assert kinds == {"trigger", "stop"}
    up = {"trigger_price": 100.0, "direction": "above", "action": "add"}
    assert _crossings(101, 99, up)[0]["kind"] == "trigger"
    assert _crossings(99, 98, up) == []


def test_parse_takes_last_json_block():
    text = "分析…\n```json\n{\"x\": 1}\n```\n結論\n```json\n{\"market_view\": \"v\", \"decisions\": [{\"ticker\": \"NVDA\", \"action\": \"trim\"}]}\n```"
    d = _parse(text)
    assert d["decisions"][0]["action"] == "trim"
    assert _parse("沒有 JSON") is None


def test_push_format_is_short():
    d = {"ticker": "NVDA", "action": "hold", "urgency": "medium", "edge": "none", "confidence": 0.5,
         "price": 161.53, "draft_action": "trim", "first_level": {"reaction": "醜聞 → 賣", "action": "trim"},
         "headline": "很長的標題" * 10, "variant_view": "無", "base_rate": "歷史 64% 不續跌。後面一大段",
         "plan": "不再追加減碼。維持停損。等待董事會投票。", "invalidation": "董事會正式撤換；或跌破 $150",
         "scenarios": [{"name": "a", "prob": 0.5, "price": 150}, {"name": "b", "prob": 0.5, "price": 170}],
         "ev_computed_pct": -0.02, "consensus": "x" * 300, "red_team": {"verdict": "overturned", "challenge": "y" * 300},
         "push": {"situation": "盤前 -7%，前 20 天已跌 27%", "reason": "同幅度大跌歷史上 64% 不續跌，沒有新資訊優勢",
                  "plan": "不加不減，停損 $150", "change_mind": "董事會正式宣布撤換"}}
    msg = format_push(d, "很長的盤勢" * 20)
    lines = msg.split("\n")
    assert lines[0] == "⚡ NVDA｜維持・別恐慌賣"
    assert lines[1:5] == ["盤前 -7%，前 20 天已跌 27%", "理由：同幅度大跌歷史上 64% 不續跌，沒有新資訊優勢",
                          "操作：不加不減，停損 $150", "改變主意：董事會正式宣布撤換"]
    assert "草稿減碼→反方改維持" in lines[5]
    assert len(lines) <= 7 and len(msg) < 300 and "*" not in msg
    assert "x" * 50 not in msg and "很長的盤勢" not in msg      # 共識、反方全文、盤勢都不進推播


def test_push_format_fallback_without_summary():
    msg = format_push({"ticker": "MU", "action": "trim", "urgency": "high", "edge": "weak",
                       "headline": "記憶體報價轉弱，先減碼。其餘說明", "variant_view": "市場還在追 HBM 敘事，忽略 DRAM 現貨價連三週下跌；後續很長",
                       "plan": "減碼 1/3，$780 以下再減。停損 $700", "invalidation": "現貨價止跌回升"})
    assert "理由：市場還在追 HBM 敘事，忽略 DRAM 現貨價連三週下跌" in msg
    assert "操作：減碼 1/3，$780 以下再減" in msg and "其餘說明" not in msg


# ── 重複推播（2026-11-12：同一個 NVDA 故事被推兩次）──────────────────────────

@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    from src.intraday import store
    monkeypatch.setattr(store, "DIR", tmp_path)
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "t.db")
    store.init()
    return store


def _news(store, nid, title, tags):
    import json
    with store.conn() as c:
        c.execute("INSERT INTO news (id,ticker,title,fetched_at,published_at,severity,tags) VALUES (?,?,?,?,?,?,?)",
                  (nid, "NVDA", title, store.now_iso(), store.now_iso(), "high", json.dumps(tags)))


def _snap():
    return {"session": "closed", "market_state": "CLOSED", "indexes": {}, "stocks": {"NVDA": {"held": True}}}


def test_followup_story_does_not_wake_manager(tmpdb):
    from src.intraday import triage
    _news(tmpdb, "a", "Nvidia board weighs ousting Jensen Huang", ["exec"])
    first = triage.detect(_snap(), [{"id": "a", "ticker": "NVDA", "severity": "high", "tags": ["exec"],
                                      "title": "Nvidia board weighs ousting Jensen Huang"}])
    assert [e["kind"] for e in first] == ["news"]
    with tmpdb.conn() as c:
        c.execute("INSERT INTO decisions (created_at,ticker,action,urgency,price,pushed) VALUES (?,?,?,?,?,1)",
                  (tmpdb.now_iso(), "NVDA", "trim", "high", 161.4))
        c.execute("UPDATE events SET decision_id=1")
    # 後續報導：類別（exec）已經出現過
    _news(tmpdb, "b", "Nvidia CEO ouster talks continue", ["exec"])
    second = triage.detect(_snap(), [{"id": "b", "ticker": "NVDA", "severity": "high", "tags": ["exec"],
                                       "title": "Nvidia CEO ouster talks continue"}])
    assert [e["kind"] for e in second] == ["followup"]
    assert triage.pending() == []          # 併進既有決策，不叫經理人
    # 新的事件類別（下修財測）仍然是重大
    _news(tmpdb, "c", "Nvidia cuts guidance", ["guidance_cut"])
    third = triage.detect(_snap(), [{"id": "c", "ticker": "NVDA", "severity": "high", "tags": ["guidance_cut"],
                                      "title": "Nvidia cuts guidance"}])
    assert [e["kind"] for e in third] == ["news"]


def test_same_decision_not_pushed_twice(tmpdb):
    from src.intraday.agent import should_push
    with tmpdb.conn() as c:
        c.execute("INSERT INTO decisions (created_at,ticker,action,urgency,price,pushed) VALUES (?,?,?,?,?,1)",
                  (tmpdb.now_iso(), "NVDA", "trim", "high", 161.38))
    assert should_push({"ticker": "NVDA", "action": "trim", "urgency": "high", "price": 160.9}) is None
    assert "動作改變" in should_push({"ticker": "NVDA", "action": "exit", "urgency": "high", "price": 160.9})
    assert "價格" in should_push({"ticker": "NVDA", "action": "trim", "urgency": "high", "price": 155.0})
    assert should_push({"ticker": "MU", "action": "trim", "urgency": "high", "price": 800}) == ""


# ── 第二層思考的程式守門 ─────────────────────────────────────────────────────

def test_compute_ev_normalizes_probs():
    from src.intraday.agent import compute_ev
    sc = [{"prob": 0.3, "price": 140}, {"prob": 0.5, "price": 165}, {"prob": 0.2, "price": 185}]
    assert compute_ev(sc, 160) == round(0.3 * -12.5 + 0.5 * 3.125 + 0.2 * 15.625, 2)
    assert compute_ev([{"prob": 3, "price": 110}, {"prob": 1, "price": 90}], 100) == 5.0   # 機率沒加總為 1
    assert compute_ev(None, 100) is None


def test_guard_no_edge_no_trade():
    from src.intraday.agent import apply_guards
    d = apply_guards({"action": "trim", "urgency": "high", "edge": "none"}, 160, held=True)
    assert d["action"] == "hold" and d["guard"] and d["urgency"] == "low"
    # 硬規則放行
    d = apply_guards({"action": "trim", "urgency": "high", "edge": "none", "rule_based": True}, 160, held=True)
    assert d["action"] == "trim" and "guard" not in d


def test_guard_action_must_match_ev():
    from src.intraday.agent import apply_guards
    up = [{"prob": 0.6, "price": 180}, {"prob": 0.4, "price": 155}]      # EV ≈ +6.25%
    d = apply_guards({"action": "trim", "urgency": "high", "edge": "weak", "scenarios": up}, 160, held=True)
    assert d["action"] == "hold" and "自相矛盾" in d["guard"][0]
    down = [{"prob": 0.7, "price": 140}, {"prob": 0.3, "price": 165}]
    d = apply_guards({"action": "add", "urgency": "medium", "edge": "weak", "scenarios": down}, 160, held=True)
    assert d["action"] == "watch"
    d = apply_guards({"action": "add", "urgency": "medium", "edge": "strong", "scenarios": up}, 160, held=True)
    assert d["action"] == "add" and "guard" not in d


def test_push_worthy():
    from src.intraday.agent import push_worthy
    assert push_worthy({"action": "trim", "edge": "weak"})
    assert not push_worthy({"action": "hold", "edge": "none"})
    # 「第一層會賣、第二層說別動」：真的大跌才推
    assert push_worthy({"action": "hold", "edge": "none", "first_level": {"action": "trim"}, "move_pct": -7.0})
    assert not push_worthy({"action": "hold", "edge": "none", "first_level": {"action": "trim"}, "move_pct": -1.9})
    assert push_worthy({"action": "stop_loss", "edge": "none"})
    # 晨報已經說過的同一個動作不重推
    assert not push_worthy({"action": "stop_loss", "edge": "none", "morning_action": "stop_loss", "vs_morning": "confirm"})
    assert push_worthy({"action": "stop_loss", "edge": "none", "morning_action": "hold", "vs_morning": "revise"})


def _live(chg, z, held=True):
    return {"session": "regular", "market_state": "REGULAR", "indexes": {},
            "stocks": {"NVDA": {"held": held, "market_state": "REGULAR", "change_pct": chg, "z": z,
                                "excess_spy": chg, "live_price": 100}}}


def test_news_without_price_reaction_does_not_wake(tmpdb):
    from src.intraday import triage
    _news(tmpdb, "q", "Nvidia faces probe", ["legal"])
    ev = triage.detect(_live(0.4, 0.2), [{"id": "q", "ticker": "NVDA", "severity": "high", "tags": ["legal"],
                                           "title": "Nvidia faces probe"}])
    assert [(e["kind"], e["urgency"]) for e in ev] == [("news", "low")]
    assert triage.wake_set(triage.pending()) == []


def test_news_with_price_reaction_wakes(tmpdb):
    from src.intraday import triage
    _news(tmpdb, "r", "Nvidia faces probe", ["legal"])
    ev = triage.detect(_live(-3.5, -1.8), [{"id": "r", "ticker": "NVDA", "severity": "high", "tags": ["legal"],
                                             "title": "Nvidia faces probe"}])
    assert ("news", "high") in [(e["kind"], e["urgency"]) for e in ev]
    assert triage.wake_set(triage.pending())


def test_quiet_news_wakes_once_price_reacts_later(tmpdb):
    from src.intraday import triage
    _news(tmpdb, "s", "Nvidia faces probe", ["legal"])
    triage.detect(_live(0.4, 0.2), [{"id": "s", "ticker": "NVDA", "severity": "high", "tags": ["legal"],
                                      "title": "Nvidia faces probe"}])
    later = triage.detect(_live(-3.2, -1.6), [])
    assert [e["kind"] for e in later] == ["news_react"]
    wake = triage.wake_set(triage.pending())
    assert {e["kind"] for e in wake} == {"news", "news_react"}      # 稍早的新聞當背景一起帶
    assert triage.detect(_live(-3.4, -1.7), []) == []               # 一天只叫一次
