#!/usr/bin/env python3
"""決策反思記憶 —— 已結算的戰情官決策 → 一段教訓 → 下次同一檔決策時餵回去。

參考 TradingAgents（TauricResearch 0.7.x）的 memory/reflection.py 與 memory/log.py：
它在每筆決策持有期滿後，用實際報酬與相對基準的 alpha 結算，叫 LLM 寫 2–4 句反思，
下次分析同一檔時，經理會讀到「同檔最近的教訓＋其他檔的教訓」。

stock-radar 原本的決策帳本（decision_ledger.py）只有**統計**（各類決策勝率、平均超額），
缺的是「這一檔上次為什麼錯」。這支補上：

  1. 取 compute_ledger() 已算好的 track_record.rows（觸發日起 5 交易日、相對同業 ETF 超額），
     挑還沒反思過、有資訊量的（非維持類全收；維持類只收跑輸 ≥4% 的，每檔每次取最差一筆）。
  2. 一次 claude -p（精簡模式、無工具）批次寫教訓，存 data/agent/lessons/lessons.jsonl。
  3. lessons_section()：簡報用；只給「結算日 ≤ as_of」的教訓（TradingAgents #1251：
     回補或重跑歷史日期時，不能讀到當時還不知道的結果）。
  4. lessons_for_ticker()：盤中經理人證據包用（src/intraday/second_level.py）。

失敗一律安靜略過：教訓是加分項，不能拖垮 05:30 的戰情官。

CLI：
    uv run python scripts/decision_lessons.py                  # 用最新帳本結算＋反思
    uv run python scripts/decision_lessons.py --show NVDA,AMD  # 看簡報段落
"""
import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

LESSON_DIR = PROJECT_ROOT / "data" / "agent" / "lessons"
STORE = LESSON_DIR / "lessons.jsonl"
JOURNAL_DIR = PROJECT_ROOT / "data" / "agent" / "journal"
LEDGER_DIR = PROJECT_ROOT / "data" / "agent" / "ledger"
TAIPEI_TZ = ZoneInfo("Asia/Taipei")

MAX_NEW_PER_RUN = 20          # 一次 claude 呼叫最多寫幾筆（控制 token）
HOLD_MIN_UNDERPERF = -4.0     # 維持類只有跑輸同業 ≥4% 才值得寫教訓
SECTION_MAX_CHARS = 1800

ACTION_ZH = {"open": "建倉", "add": "加倉", "buy": "買進", "accumulate": "分批買進", "hold": "維持",
             "trim": "減碼", "reduce": "減碼", "exit": "出場", "stop_loss": "停損", "sell": "賣出",
             "sell_short": "放空", "avoid": "迴避"}

REFLECT_SYSTEM = """你是 Arthur 的投資戰情官，正在檢討自己過去的決策（結果已經揭曉）。
每筆決策附了：當時動作與一句話論點、生效日起 5 個交易日的報酬、相對同業 ETF 的超額報酬、期間最大不利走勢。
對每一筆寫 2–3 句繁體中文純文字，合計 120 字以內（不要條列、不要標題、不要 markdown）：
1. 引用超額報酬數字，說這次方向判斷對或錯；5 個交易日可能短於論點原本的時間框架，太短無法判斷時要明講，不要把短期波動當成論點失敗。
2. 論點裡哪一部分被這段走勢支持或推翻。
3. 一條下次遇到類似情境可以直接套用的具體教訓（例如：「財報前一週不在 RSI>70 時加倉」），不要空話。
看多類（建倉／加倉／維持）超額為正＝對；防禦類（減碼／出場／停損）超額為負＝對（躲掉了下跌）。
只輸出 JSON：{"lessons":[{"id":"…","lesson":"…"}]}，id 照抄輸入。"""


# ── 存取 ───────────────────────────────────────────────────────────────────────

def load_lessons() -> list[dict]:
    if not STORE.exists():
        return []
    out = []
    for line in STORE.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _key(row: dict) -> str:
    """同一檔、同一動作、同一 ISO 週只寫一筆教訓：戰情官常連續好幾天對同一檔喊同一個動作，
    逐筆反思會得到一堆幾乎一樣的教訓，擠掉其他檔。"""
    y, w, _ = date.fromisoformat(row["date"]).isocalendar()
    return f"{y}-W{w:02d}|{row['ticker']}|{row['action']}"


def _journal_decision(d: str, ticker: str, action: str) -> dict:
    try:
        j = json.loads((JOURNAL_DIR / f"{d}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    for dec in j.get("decisions") or []:
        if str(dec.get("ticker", "")).upper() == ticker and str(dec.get("action", "")).lower() == action:
            return dec
    return {}


def _candidates(track_record: dict, done: set[str]) -> list[dict]:
    rows = [r for r in (track_record or {}).get("rows") or [] if r.get("score") is not None]
    rows = [r for r in rows if _key(r) not in done
            and (r["action"] != "hold" or r["score"] <= HOLD_MIN_UNDERPERF)]
    best: dict[str, dict] = {}                 # 每個週鍵留 |超額| 最大的那筆
    for r in rows:
        k = _key(r)
        if k not in best or abs(r["score"]) > abs(best[k]["score"]):
            best[k] = r
    picked = list(best.values())
    picked.sort(key=lambda r: -abs(r["score"]))
    return picked


# ── 結算＋反思 ─────────────────────────────────────────────────────────────────

def settle_and_reflect(analysis_date: date, ledger_data: dict | None, max_new: int = MAX_NEW_PER_RUN) -> dict:
    """新結算的決策寫教訓並落地；回 {"new": n, "skipped": reason?}。永不 raise。"""
    try:
        tr = (ledger_data or {}).get("track_record")
        if not tr:
            return {"new": 0, "skipped": "no_track_record"}
        existing = load_lessons()
        cands = _candidates(tr, {e["key"] for e in existing})[:max_new]
        if not cands:
            return {"new": 0, "skipped": "nothing_new"}
        items = []
        for i, r in enumerate(cands):
            dec = _journal_decision(r["date"], r["ticker"], r["action"])
            items.append({
                "id": str(i), "row": r, "dec": dec,
                "text": (f"id={i}｜{r['ticker']}｜{r['date']} {ACTION_ZH.get(r['action'], r['action'])}"
                         f"（{'觸發日' if r.get('basis') == 'triggered' else '決策日'} {r['effective_date']} 起算）\n"
                         f"論點：{dec.get('thesis') or '（無）'}｜觸發：{dec.get('trigger') or '—'}｜"
                         f"停損：{dec.get('stop') or '—'}｜信心：{dec.get('confidence') or '—'}\n"
                         f"結果：5 日報酬 {r['fwd_pct']:+.1f}%｜相對 {r.get('sector_bench') or 'SPY'} 超額 "
                         f"{(r.get('alpha_sector_pct') if r.get('alpha_sector_pct') is not None else r.get('alpha_spy_pct') or 0):+.1f}%"
                         f"｜最大不利走勢 {r.get('mae_pct', 0):+.1f}%"),
            })
        lib = PROJECT_ROOT.parent / "scripts" / "lib"
        if str(lib) not in sys.path:
            sys.path.insert(0, str(lib))
        import claude_guard as guard  # noqa: PLC0415
        if guard.blocked_until():
            return {"new": 0, "skipped": "quota"}
        res = guard.run("\n\n".join(it["text"] for it in items), model="sonnet", timeout=300,
                        extra_args=guard.oneshot_args(REFLECT_SYSTEM))
        m = re.search(r"\{.*\}", res.text or "", re.S)
        lessons = {str(x.get("id")): str(x.get("lesson") or "").strip()
                   for x in (json.loads(m.group(0)).get("lessons") or [])} if m else {}
        now = datetime.now(TAIPEI_TZ).isoformat(timespec="seconds")
        LESSON_DIR.mkdir(parents=True, exist_ok=True)
        n = 0
        with STORE.open("a", encoding="utf-8") as fh:
            for it in items:
                text = lessons.get(it["id"])
                if not text:
                    continue
                r, dec = it["row"], it["dec"]
                fh.write(json.dumps({
                    "key": _key(r), "ticker": r["ticker"], "date": r["date"],
                    "effective_date": r["effective_date"], "action": r["action"], "group": r.get("group"),
                    "thesis": dec.get("thesis"), "fwd_pct": r["fwd_pct"],
                    "alpha_pct": r.get("alpha_sector_pct") if r.get("alpha_sector_pct") is not None
                    else r.get("alpha_spy_pct"),
                    "bench": r.get("sector_bench") or "SPY", "score": r["score"],
                    "resolved": analysis_date.isoformat(), "lesson": text, "created_at": now,
                }, ensure_ascii=False) + "\n")
                n += 1
        return {"new": n}
    except Exception as e:  # noqa: BLE001
        return {"new": 0, "skipped": f"error: {type(e).__name__}: {e}"[:200]}


# ── 讀取（簡報／盤中證據包）───────────────────────────────────────────────────

def _visible(as_of: date | None) -> list[dict]:
    rows = load_lessons()
    if as_of is not None:
        rows = [r for r in rows if r.get("resolved", "") <= as_of.isoformat()]
    return sorted(rows, key=lambda r: (r["date"], r.get("created_at", "")), reverse=True)


def _line(r: dict) -> str:
    ok = "✅" if r["score"] > 0 else "❌"
    return (f"- {ok} {r['ticker']} {r['date'][5:]} {ACTION_ZH.get(r['action'], r['action'])}"
            f"（5 日超額 {r['alpha_pct']:+.1f}% vs {r['bench']}）：{r['lesson']}")


def lessons_for_ticker(ticker: str, as_of: date | None = None, n: int = 3) -> list[str]:
    t = ticker.upper()
    return [_line(r) for r in _visible(as_of) if r["ticker"] == t][:n]


def lessons_section(tickers, as_of: date | None = None, n_same: int = 2, n_cross: int = 3,
                    max_chars: int = SECTION_MAX_CHARS) -> str:
    """簡報段落：持倉／今日決策標的的同檔教訓，加幾筆其他檔的近期大錯／大對（跨檔通則）。"""
    rows = _visible(as_of)
    if not rows:
        return ""
    want = {t.upper() for t in tickers}
    same, per = [], {}
    for r in rows:
        if r["ticker"] in want and per.get(r["ticker"], 0) < n_same:
            same.append(r)
            per[r["ticker"]] = per.get(r["ticker"], 0) + 1
    used = {id(r) for r in same}
    cross = sorted((r for r in rows[:60] if id(r) not in used and r["ticker"] not in want),
                   key=lambda r: -abs(r["score"]))[:n_cross]
    if not same and not cross:
        return ""
    L = ["## 📚 過往決策教訓（已結算，參考 TradingAgents 反思記憶）",
         "> 同一檔你之前怎麼判斷、結果如何、學到什麼。今天的決策若跟教訓相衝突，要在 thesis 說明為什麼這次不同。",
         ""]
    if same:
        L += [_line(r) for r in same]
    if cross:
        L += ["", "其他檔的近期教訓（跨檔通則）："] + [_line(r) for r in cross]
    out = "\n".join(L)
    return out if len(out) <= max_chars else out[:max_chars].rsplit("\n", 1)[0] + "\n…"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", default="")
    ap.add_argument("--date", default="")
    ap.add_argument("--max", type=int, default=MAX_NEW_PER_RUN)
    a = ap.parse_args()
    d = date.fromisoformat(a.date) if a.date else datetime.now(TAIPEI_TZ).date()
    if a.show:
        print(lessons_section(a.show.split(","), as_of=d) or "（沒有教訓）")
        return 0
    files = sorted(LEDGER_DIR.glob("*.json"))
    if not files:
        print("沒有帳本")
        return 1
    ledger = json.loads(files[-1].read_text(encoding="utf-8"))
    print(f"帳本 {files[-1].name}：", settle_and_reflect(d, ledger, max_new=a.max))
    return 0


if __name__ == "__main__":
    sys.exit(main())
