"""盤中經理人：事件 → 資料包 → claude -p（agent/ 目錄，「⚡ 盤中事件」模式）→ 決策 → 存檔 → 推播。

一輪最多處理 MAX_TICKERS 檔（同一輪的事件合併成一次呼叫，省額度也讓它看得到彼此的關聯，
例如半導體一起跌時不會對每檔各下一個獨立結論）。
額度走 Arthur_App/scripts/lib/claude_guard.py：撞牆就改推「規則版」警報，不讓事件無聲消失。
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import store
from . import second_level
from .news import TAG_ZH

PROJECT_ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = PROJECT_ROOT / "agent"
CONFIG_PATH = store.DIR / "config.json"
TPE = ZoneInfo("Asia/Taipei")
ET = ZoneInfo("America/New_York")

_GUARD_LIB = PROJECT_ROOT.parent / "scripts" / "lib"
if str(_GUARD_LIB) not in sys.path:
    sys.path.insert(0, str(_GUARD_LIB))

DEFAULT_CONFIG = {
    "enabled": True,          # 整條管線
    "agent_enabled": True,    # 關掉就只推規則版警報
    "push": True,             # Telegram
    "model": "sonnet",
    "max_turns": 6,           # 14→6（2026-11-14）：SOP 本來就說 4–5 次工具呼叫，多的回合只是在燒上下文
    "max_tickers_per_run": 4,
    "max_runs_per_day": 8,    # 美東一個交易日；20→8，只剩大幅波動／條件穿越會叫醒
    "min_gap_minutes": 20,    # 兩次叫醒之間；high 事件不受限
    "red_team": True,         # 第二階段反方審查（沒工具、約 20–40 秒）
    "red_team_only_trades": True,   # 草稿全是 hold/watch/avoid 就免審（沒有交易可挑戰）
    "red_team_model": None,   # None＝跟經理人同一個模型
}

# claude -p 的精簡模式（2026-11-14 實測固定開銷 63.8k → ~7k input token）：
# - 跑在 repo 外的空目錄：不會往上載入 agent/CLAUDE.md（37KB，四種模式）＋ stock-radar/CLAUDE.md（29KB）
# - 不載 user/project settings、MCP、skills；SOP 改用 --system-prompt 帶入盤中專用那一份
# 改 SOP 時記得 agent/CLAUDE.md 與 agent/intraday/*.md 兩邊同步。
LEAN_CWD = Path.home() / ".arthur-intraday-cwd"
MANAGER_PROMPT = AGENT_DIR / "intraday" / "manager.md"
RED_TEAM_PROMPT = AGENT_DIR / "intraday" / "red_team.md"
LEAN_ARGS = ["--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands",
             "--no-session-persistence"]


def _lean_cwd() -> str:
    LEAN_CWD.mkdir(parents=True, exist_ok=True)
    return str(LEAN_CWD)

ACTION_ZH = {"hold": "維持", "add": "加碼", "trim": "減碼", "exit": "出場", "stop_loss": "停損",
             "hedge": "避險", "open": "建倉", "watch": "觀察", "avoid": "不碰"}
URGENCY_ZH = {"high": "緊急", "medium": "留意", "low": "參考"}


def load_config() -> dict:
    try:
        return {**DEFAULT_CONFIG, **json.loads(CONFIG_PATH.read_text())}
    except Exception:
        return dict(DEFAULT_CONFIG)


def save_config(patch: dict) -> dict:
    cfg = {**load_config(), **{k: v for k, v in patch.items() if k in DEFAULT_CONFIG}}
    store.DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    return cfg


# ── 資料包 ───────────────────────────────────────────────────────────────────

def _f(v, suffix="%", nd=2):
    return "—" if v is None else f"{v:+.{nd}f}{suffix}"


def _news_block(ticker: str, hours: int = 24, limit: int = 5) -> list[str]:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = store.rows("SELECT * FROM news WHERE ticker=? AND fetched_at>=? ORDER BY fetched_at DESC LIMIT ?",
                      (ticker, since, limit))
    out = []
    for n in rows:
        t = datetime.fromisoformat(n["published_at"] or n["fetched_at"]).astimezone(TPE).strftime("%m/%d %H:%M")
        tags = "、".join(TAG_ZH.get(x, x) for x in (n["tags"] or []) if not x.startswith("8k_"))
        px = (f"｜進來時股價 ${n['price_at_fetch']:g}（當日 {_f(n['change_pct_at_fetch'])}）"
              if n.get("price_at_fetch") else "")
        url = f"\n    {n['url']}" if n["severity"] == "high" else ""   # 只有重大新聞值得 WebFetch 查證
        out.append(f"  - [{t} 台北｜{n['severity']}{'｜' + tags if tags else ''}] {n['title']}"
                   f"（{n['source']}）{px}{url}")
    return out


def _options_line(ticker: str) -> str | None:
    try:
        from src.options_flow import load_snapshot
        snap = load_snapshot()
        r = (snap or {}).get("tickers", {}).get(ticker)
        if r and r.get("insight"):
            return f"選擇權大單（{snap['trade_date']} 盤後）：{r['insight']['headline']}"
    except Exception:
        pass
    return None


def _prior_decisions(ticker: str) -> list[str]:
    since = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat(timespec="seconds")
    rows = store.rows("SELECT * FROM decisions WHERE ticker=? AND created_at>=? ORDER BY id", (ticker, since))
    out = []
    for d in rows:
        t = datetime.fromisoformat(d["created_at"]).astimezone(TPE).strftime("%H:%M")
        out.append(f"  - {t} 台北｜{ACTION_ZH.get(d['action'], d['action'])}（價 ${d['price']}）｜{d['headline']}")
    return out


def build_brief(events: list[dict], snap: dict) -> str:
    now_tpe = datetime.now(TPE).strftime("%Y-%m-%d %H:%M")
    now_et = datetime.now(ET).strftime("%H:%M")
    L: list[str] = [f"## ⚡ 盤中事件簡報｜{now_tpe} 台北（美東 {now_et}，市場狀態 {snap.get('market_state')}）", ""]

    idx = snap["indexes"]
    L.append("### 大盤")
    for k, v in (snap.get("ext_indexes") or {}).items():
        L.append(f"- {k} {'盤前' if snap.get('session') == 'pre' else '盤後'} ${v['price']}（{_f(v.get('change_pct'))}）")
    if snap.get("session") in ("pre", "post"):
        L.append("下面這行是**最近一個正規盤**的收盤與漲跌（不是現在）；現在的方向看上面的延長盤報價：")
    L.append("｜".join(f"{s.replace('^', '')} {(idx.get(s) or {}).get('price', '—')}（{_f((idx.get(s) or {}).get('change_percent'))}）"
                      for s in ("SPY", "QQQ", "IWM", "^VIX", "TLT", "UUP")))
    secs = sorted(((k, v) for k, v in snap["sectors"].items() if v is not None), key=lambda kv: -kv[1])
    L.append("板塊 ETF（強→弱）：" + "｜".join(f"{k} {_f(v, nd=1)}" for k, v in secs))
    regime = next((s["morning"].get("journal_date") for s in snap["stocks"].values() if s.get("morning")), None)
    if regime:
        L.append(f"（晨報 {regime} 判定的市場 regime 見各檔「晨報」欄）")
    L.append("")

    L.append("### 觸發事件")
    for e in events:
        if e["urgency"] != "low":
            L.append(f"- [{URGENCY_ZH.get(e['urgency'], e['urgency'])}｜{e['kind']}] {e['summary']}")
    bg = [e for e in events if e["urgency"] == "low"]
    if bg:
        L.append("背景（同檔稍早的消息，當時股價沒大動所以沒叫你；現在一起看）：")
        L.extend(f"- [{e['kind']}] {e['summary']}" for e in bg)
    L.append("")

    try:
        L.extend(second_level.render_self_calibration())
    except Exception:
        pass

    tickers = []
    for e in events:
        if e["ticker"] != "MARKET" and e["ticker"] not in tickers:
            tickers.append(e["ticker"])
    if not tickers:   # 純大盤事件：看部位最大的幾檔
        held = [s for s in snap["stocks"].values() if s.get("held")]
        held.sort(key=lambda s: -max((s.get("portfolio_weights") or {"": 0}).values()))
        tickers = [s["ticker"] for s in held[:6]]

    for t in tickers:
        s = snap["stocks"].get(t)
        if not s:
            continue
        L.append(f"### {t}")
        if s.get("ext_price"):
            lbl = "盤前" if s.get("session") == "pre" else "盤後"
            L.append(f"- **{lbl}現價 ${s['ext_price']}**（相對最近收盤 ${s['price']} {_f(s['ext_change_pct'])}"
                     f"｜相對 SPY {_f(s['ext_excess_spy'])}｜{_f(s['ext_z'], 'σ')}）← 下單請以這個價格為準")
            L.append(f"- 最近一個正規盤：收 ${s['price']}｜{_f(s['change_pct'])}｜相對 SPY {_f(s['excess_spy'])}"
                     f"｜相對 {s['sector_etf']} {_f(s['excess_sector'])}（60 日日波動 {s['daily_vol']}%）")
        else:
            L.append(f"- 現價 ${s['price']}｜當日 {_f(s['change_pct'])}｜相對 SPY {_f(s['excess_spy'])}"
                     f"｜相對 {s['sector_etf']} {_f(s['excess_sector'])}｜{_f(s['z'], 'σ')}（60 日日波動 {s['daily_vol']}%）")
        if s.get("held"):
            w = "、".join(f"{k} {v:.1f}%" for k, v in (s.get("portfolio_weights") or {}).items()) or "—"
            L.append(f"- 持倉：{s['shares']:g} 股｜均價 ${s['avg_cost']:.2f}｜未實現 {_f(s['unrealized_pct'])}｜組合權重 {w}")
        else:
            L.append("- 未持有（觀察名單）")
        m = s.get("morning")
        if m:
            L.append(f"- 晨報（{m['journal_date']}）：{ACTION_ZH.get(m['action'], m['action'])}｜觸發：{m.get('trigger') or '—'}"
                     f"｜停損 {m.get('stop') or '—'}｜風險 {m.get('risk_level')}｜信心 {m.get('confidence')}")
            L.append(f"  論點：{m.get('thesis')}")
        for x in s.get("crossings") or []:
            L.append(f"- ⚠️ {x['text']}")
        ol = _options_line(t)
        if ol:
            L.append(f"- {ol}")
        ex_move = s.get("ext_excess_spy") if s.get("ext_price") else s.get("excess_spy")
        try:
            L.extend(second_level.render_ticker(t, ex_move, s.get("live_price") or s.get("price")))
        except Exception as exc:
            L.append(f"- （第二層證據計算失敗：{exc}）")
        prior = _prior_decisions(t)
        if prior:
            L.append("- 今天稍早你給過的盤中**建議**（要延續或明說為何改變）。⚠️ 這些只是建議、沒有成交紀錄，"
                     "**不准寫成「已減碼／已執行」**；持股數以上面的持倉為準。")
            L.extend(prior)
        news = _news_block(t)
        L.append("- 近 24 小時新聞：" if news else "- 近 24 小時新聞：（無）")
        L.extend(news)
        L.append("")

    # 第二層思考框架與 JSON schema 已在 system prompt（agent/intraday/manager.md），這裡不再重複
    L += [
        "---",
        "依 SOP 對每檔走完第二層思考（第一層反應 → 已定價 → 差異觀點 → 基準率 → 情境 → edge），"
        "工具呼叫最多 4–5 次，最後一段輸出 ```json 決策。",
    ]
    return "\n".join(L)


# ── 執行 ─────────────────────────────────────────────────────────────────────

def _parse(text: str) -> dict | None:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
    cands = blocks[::-1] or [text[text.find("{"): text.rfind("}") + 1]]
    for b in cands:
        try:
            d = json.loads(b)
            if isinstance(d, dict) and isinstance(d.get("decisions"), list):
                return d
        except ValueError:
            continue
    return None


def runs_today() -> list[dict]:
    day0 = datetime.now(ET).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return store.rows("SELECT * FROM runs WHERE started_at>=? AND status IN ('ok','error')",
                      (day0.isoformat(timespec="seconds"),))


def budget_ok(events: list[dict], cfg: dict) -> tuple[bool, str]:
    today = runs_today()
    if len(today) >= cfg["max_runs_per_day"]:
        return False, f"今日已叫醒 {len(today)} 次（上限 {cfg['max_runs_per_day']}）"
    if today and not any(e["urgency"] == "high" for e in events):
        last = datetime.fromisoformat(max(r["started_at"] for r in today))
        gap = (datetime.now(timezone.utc) - last).total_seconds() / 60
        if gap < cfg["min_gap_minutes"]:
            return False, f"距上次 {gap:.0f} 分鐘（< {cfg['min_gap_minutes']}），非緊急事件延到下一輪"
    return True, ""


def run(events: list[dict], snap: dict, cfg: dict | None = None) -> dict:
    """叫經理人處理一批事件。回 {status, decisions, run_id, ...}。"""
    try:
        import claude_guard as guard
    except ModuleNotFoundError:
        from src import claude_guard as guard

    cfg = cfg or load_config()
    # 同檔多事件合併，緊急的先
    events = sorted(events, key=lambda e: (e["urgency"] != "high", -e["id"]))
    chosen, tickers = [], []
    for e in events:
        if e["ticker"] not in tickers:
            if len(tickers) >= cfg["max_tickers_per_run"]:
                continue
            tickers.append(e["ticker"])
        chosen.append(e)

    brief = build_brief(chosen, snap)
    # 跨行程的鎖：backend 的 intraday_loop 跟手動 CLI／API 是不同行程，記憶體裡的旗標互相看不到，
    # 實測兩邊同一分鐘各叫一次經理人處理同一批事件。BEGIN IMMEDIATE 讓「查有沒有在跑 → 登記」原子化。
    with store.conn() as c:
        c.execute("BEGIN IMMEDIATE")
        stale = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat(timespec="seconds")
        if c.execute("SELECT 1 FROM runs WHERE status='running' AND started_at>=?", (stale,)).fetchone():
            return {"status": "busy"}
        run_id = c.execute("INSERT INTO runs (started_at,status,tickers) VALUES (?,?,?)",
                           (store.now_iso(), "running", ",".join(tickers))).lastrowid

    def finish(status, **kw):
        with store.conn() as c:
            c.execute("UPDATE runs SET finished_at=?,status=?,market_view=?,cost_usd=?,error=?,session_id=? WHERE id=?",
                      (store.now_iso(), status, kw.get("market_view"), kw.get("cost"), kw.get("error"),
                       kw.get("session_id"), run_id))

    t0 = time.time()
    try:
        res = guard.run(
            brief, cwd=_lean_cwd(), timeout=600, model=cfg["model"],
            extra_args=[*LEAN_ARGS, "--system-prompt", MANAGER_PROMPT.read_text(),
                        "--tools", "Bash,WebSearch,WebFetch",
                        "--allowed-tools", "Bash(curl http://127.0.0.1:6000/*) WebSearch WebFetch",
                        "--max-turns", str(cfg["max_turns"])])
    except guard.QuotaExceeded as e:
        finish("quota", error=str(e))
        _push_fallback(chosen, f"經理人額度用罄（{e}），以下是規則偵測到的事件，請自行判斷")
        _mark(chosen, -run_id)
        return {"status": "quota", "run_id": run_id}
    except Exception as e:
        finish("error", error=str(e)[:500])
        _push_fallback(chosen, f"經理人執行失敗（{str(e)[:80]}），以下是規則偵測到的事件")
        _mark(chosen, -run_id)
        return {"status": "error", "run_id": run_id, "error": str(e)}

    parsed = _parse(res.text or "")
    if not parsed:
        finish("error", error="解析不到 JSON 決策", session_id=res.session_id, cost=res.cost_usd)
        _push_fallback(chosen, "經理人回覆格式錯誤，以下是規則偵測到的事件")
        _mark(chosen, -run_id)
        return {"status": "error", "run_id": run_id, "raw": (res.text or "")[:2000]}

    # ── 第二階段：反方審查（沒有工具、只看同一份資料＋草稿）──────────────────
    cost = res.cost_usd or 0
    draft = parsed
    has_trade = any(d.get("action") in TRADE_ACTIONS | {"stop_loss"} for d in draft["decisions"])
    if cfg.get("red_team", True) and cfg.get("red_team_only_trades", True) and not has_trade:
        for d in draft["decisions"]:
            d["red_team"] = {"verdict": "skipped", "challenge": "草稿沒有交易動作，免審"}
    elif cfg.get("red_team", True):
        try:
            rt = guard.run(build_red_team_prompt(brief, draft), cwd=_lean_cwd(), timeout=300,
                           model=cfg.get("red_team_model") or cfg["model"],
                           extra_args=[*LEAN_ARGS, "--system-prompt", RED_TEAM_PROMPT.read_text(),
                                       "--tools", "", "--max-turns", "1"])
            cost += rt.cost_usd or 0
            reviewed = _parse(rt.text or "")
            if reviewed:
                parsed = reviewed
            else:
                for d in draft["decisions"]:
                    d["red_team"] = {"verdict": "skipped", "challenge": "反方審查回覆格式錯誤，採用草稿"}
        except guard.QuotaExceeded:
            for d in draft["decisions"]:
                d["red_team"] = {"verdict": "skipped", "challenge": "額度不足，未經反方審查"}
        except Exception as exc:
            for d in draft["decisions"]:
                d["red_team"] = {"verdict": "skipped", "challenge": f"反方審查失敗：{str(exc)[:80]}"}
    draft_actions = {(d.get("ticker") or "").upper(): d.get("action") for d in draft["decisions"]}
    for d in parsed["decisions"]:
        t = (d.get("ticker") or "").upper()
        st_ = snap["stocks"].get(t) or {}
        d["draft_action"] = draft_actions.get(t)
        mv = st_.get("ext_change_pct") if st_.get("ext_price") else st_.get("change_pct")
        d["move_pct"] = mv
        d["morning_action"] = (st_.get("morning") or {}).get("action")
        apply_guards(d, st_.get("live_price") or st_.get("price"), held=bool(st_.get("held")))

    spy_px = ((snap.get("ext_indexes") or {}).get("SPY") or {}).get("price") \
        or (snap["indexes"].get("SPY") or {}).get("price")
    saved = []
    with store.conn() as c:
        for d in parsed["decisions"]:
            t = (d.get("ticker") or "").upper()
            if not t:
                continue
            st_ = snap["stocks"].get(t) or {}
            px = st_.get("live_price") or st_.get("price") or ((snap["indexes"].get(t) or {}).get("price"))
            body = {k: v for k, v in d.items() if k not in ("ticker", "action", "urgency", "confidence", "headline")}
            did = c.execute(
                "INSERT INTO decisions (created_at,run_id,ticker,action,urgency,confidence,headline,body,price,spy_price)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (store.now_iso(), run_id, t, d.get("action") or "watch", d.get("urgency") or "medium",
                 d.get("confidence"), d.get("headline") or "", json.dumps(body, ensure_ascii=False), px, spy_px)
            ).lastrowid
            saved.append({"id": did, "ticker": t, **d, "price": px})
    finish("ok", market_view=parsed.get("market_view"), session_id=res.session_id, cost=cost)
    first = saved[0]["id"] if saved else -run_id
    _mark(chosen, first)

    if cfg.get("push"):
        for d in saved:
            if not push_worthy(d):
                continue                      # 沒有 edge 也不是「別衝動」的提醒：只更新頁面
            why = should_push(d)
            if why is None:
                continue                      # 跟上一則推播實質相同：只更新頁面，不再吵一次
            if _push(format_push(d, parsed.get("market_view"), update=why)):
                with store.conn() as c:
                    c.execute("UPDATE decisions SET pushed=1 WHERE id=?", (d["id"],))
    return {"status": "ok", "run_id": run_id, "decisions": saved, "market_view": parsed.get("market_view"),
            "seconds": round(time.time() - t0), "cost_usd": round(cost, 4)}


# ── 反方審查 ─────────────────────────────────────────────────────────────────

def build_red_team_prompt(brief: str, draft: dict) -> str:
    return "\n".join([
        "## 🛡️ 反方審查",
        "你是風控長，不是經理人的同事。下面是經理人看到的同一份資料，以及他的決策草稿。",
        "你**沒有工具**，只能用這份資料判斷。逐檔挑戰：",
        "1. 這是不是第一層反應換個說法？（跟著新聞方向交易、追漲殺跌、在已經大跌之後才說要減碼）",
        "2. 差異觀點有沒有證據？還是只是敘事？「市場還沒反應」要對照事件前走勢與超額漲跌才能說。",
        "3. 跟歷史基準率相反時，理由夠不夠？基準率說 64% 會反彈，憑什麼這次不會？",
        "4. 情境機率與目標價合理嗎？期望值的方向跟動作一致嗎（看空卻期望值為正＝自相矛盾）？",
        "5. 最強的反方論點是什麼？",
        "然後給出**最終決策**：可以維持（upheld）、修改（modified，例如減碼 1/2 → 1/4、或改成不動）、或推翻（overturned）。",
        "推翻不是目的 —— 草稿有證據支撐就維持。沒有 edge 的交易一律改成 hold／watch。",
        "",
        "輸出：先 2–4 行說明，最後一段 ```json，schema 跟草稿相同，每筆決策多一個欄位：",
        '`"red_team": {"verdict": "upheld|modified|overturned", "challenge": "最強的反方論點", "change": "改了什麼（沒改寫 無）"}`',
        "`push`（推到手機的四句摘要）要改成**最終決策**的版本，每欄守字數。",
        "",
        "=" * 30 + " 經理人看到的資料 " + "=" * 30,
        brief,
        "",
        "=" * 30 + " 經理人的決策草稿 " + "=" * 30,
        "```json",
        json.dumps(draft, ensure_ascii=False, indent=1),
        "```",
    ])


TRADE_ACTIONS = {"add", "open", "trim", "exit", "hedge"}
DEFENSIVE = {"trim", "exit", "hedge", "stop_loss"}
OFFENSIVE = {"add", "open"}
EV_CONFLICT_PCT = 3.0


def compute_ev(scenarios, price: float | None) -> float | None:
    """情境機率加權的期望報酬（%），機率不加總為 1 就正規化。不信任模型自己算的數字。"""
    if not price or not isinstance(scenarios, list):
        return None
    pts = []
    for sc in scenarios:
        try:
            p, tp = float(sc.get("prob")), float(sc.get("price"))
        except (TypeError, ValueError, AttributeError):
            continue
        if p > 0 and tp > 0:
            pts.append((p, tp))
    total = sum(p for p, _ in pts)
    if not pts or total <= 0:
        return None
    return round(sum(p / total * (tp / price - 1) * 100 for p, tp in pts), 2)


def apply_guards(d: dict, price: float | None, held: bool) -> dict:
    """程式守門：沒有 edge 不交易、動作要跟期望值同方向。硬規則（停損、權重上限）放行。"""
    notes = []
    ev = compute_ev(d.get("scenarios"), price)
    d["ev_computed_pct"] = ev
    rule = bool(d.get("rule_based")) or d.get("action") == "stop_loss"
    act = d.get("action")
    fallback = "hold" if held else "watch"
    if not rule and act in TRADE_ACTIONS and (d.get("edge") or "none") == "none":
        notes.append(f"edge=none 卻給「{ACTION_ZH.get(act, act)}」→ 改為{ACTION_ZH[fallback]}（沒有 edge 不交易）")
        d["action"] = fallback
    elif not rule and ev is not None:
        if act in DEFENSIVE and ev >= EV_CONFLICT_PCT:
            notes.append(f"情境期望值 {ev:+.1f}% 為正卻要{ACTION_ZH.get(act, act)} → 自相矛盾，改為{ACTION_ZH[fallback]}")
            d["action"] = fallback
        elif act in OFFENSIVE and ev <= -EV_CONFLICT_PCT:
            notes.append(f"情境期望值 {ev:+.1f}% 為負卻要{ACTION_ZH.get(act, act)} → 自相矛盾，改為觀察")
            d["action"] = "watch"
    if notes:
        d["guard"] = notes
        d["urgency"] = "low" if d["urgency"] == "high" and not rule else d.get("urgency")
    return d


CONTRARIAN_MIN_MOVE_PCT = 3.0


def push_worthy(d: dict) -> bool:
    """值得打擾的：有 edge 的動作、硬規則、或真的有恐慌／狂熱時的「別衝動」提醒。

    不推（只上 /live）：
    - 跟晨報同一個動作的重述（META 晨報就說停損，盤中又推一次「停損，待確認」）
    - 小波動的反向提醒（QCOM -1.9% ＋舊聞，「別恐慌賣」——根本沒有恐慌）
    """
    act = d.get("action")
    if d.get("morning_action") and act == d["morning_action"] and d.get("vs_morning") in (None, "confirm"):
        return False
    if d.get("rule_based") or act == "stop_loss":
        return True
    if d.get("edge") in ("weak", "strong") and act in TRADE_ACTIONS:
        return True
    fl = (d.get("first_level") or {}).get("action") if isinstance(d.get("first_level"), dict) else None
    if fl in TRADE_ACTIONS and act in ("hold", "watch"):
        return abs(d.get("move_pct") or 0) >= CONTRARIAN_MIN_MOVE_PCT
    return False


def _mark(events: list[dict], decision_id: int) -> None:
    with store.conn() as c:
        c.executemany("UPDATE events SET decision_id=? WHERE id=?", [(decision_id, e["id"]) for e in events])


# ── 推播 ─────────────────────────────────────────────────────────────────────

PUSH_REPEAT_WINDOW_H = 12
PUSH_REPEAT_MOVE_PCT = 3.0
_URG_RANK = {"low": 0, "medium": 1, "high": 2}


def should_push(d: dict) -> str | None:
    """同一檔 12 小時內推過的話，只有「實質變了」才再推。回 None＝不推；回字串＝為什麼要再推。

    實質變化：動作不同、緊急度升高、或價格離上次推播 ≥3%。同一個故事的「延續減碼」不重推。
    """
    since = (datetime.now(timezone.utc) - timedelta(hours=PUSH_REPEAT_WINDOW_H)).isoformat(timespec="seconds")
    prev = store.rows("SELECT * FROM decisions WHERE ticker=? AND pushed=1 AND id<>? AND created_at>=? "
                      "ORDER BY id DESC LIMIT 1", (d["ticker"], d.get("id") or -1, since))
    if not prev:
        return ""
    p = prev[0]
    if d.get("action") != p["action"]:
        return f"動作改變：{ACTION_ZH.get(p['action'], p['action'])} → {ACTION_ZH.get(d.get('action'), d.get('action'))}"
    if _URG_RANK.get(d.get("urgency"), 1) > _URG_RANK.get(p["urgency"], 1):
        return "緊急度升高"
    if d.get("price") and p.get("price"):
        mv = (d["price"] / p["price"] - 1) * 100
        if abs(mv) >= PUSH_REPEAT_MOVE_PCT:
            return f"距上次推播價格 {mv:+.1f}%"
    return None


def _short(text, n: int) -> str:
    """取第一句；還太長就切在 n 字內最後一個逗號／頓號（模型沒給 push 摘要時的退路）。"""
    if not text:
        return ""
    first = re.split(r"(?<=[。；;！!？?])", str(text).strip())[0].rstrip("。；;")
    if len(first) <= n:
        return first
    cut = max(first.rfind(ch, 0, n) for ch in "，,、—")
    return first[:cut].rstrip(" ，,、—") if cut >= n // 2 else first[: n - 1] + "…"


def _no_view(v) -> bool:
    return not v or str(v).strip().startswith(("無", "none", "None", "N/A"))


def _tag(d: dict) -> str:
    """反向提醒的標籤：第一層會交易、第二層說不動。"""
    fl = d.get("first_level") if isinstance(d.get("first_level"), dict) else {}
    if d.get("action") in ("hold", "watch") and fl.get("action") in DEFENSIVE:
        return "別恐慌賣"
    if d.get("action") in ("hold", "watch") and fl.get("action") in OFFENSIVE:
        return "別追高"
    return ""


def format_push(d: dict, market_view: str | None = None, update: str | None = None) -> str:
    """手機一眼看完：標題＋四行（狀況／理由／操作／改變主意）＋一行數字。完整推理在 /live。

    2026-11-12 使用者反映推播「太多太雜」（第二層思考上線後一則 15 行）。
    market_view 保留參數但不放進推播。
    """
    act = ACTION_ZH.get(d.get("action"), d.get("action"))
    tag = _tag(d)
    title = f"⚡ {d['ticker']}｜{act}" + (f"・{tag}" if tag else "")
    if d.get("urgency") == "high":
        title += "（緊急）"
    if update:
        title += f"｜更新：{update}"

    p = d.get("push") if isinstance(d.get("push"), dict) else {}
    situation = p.get("situation") or _short(d.get("headline"), 40)
    reason = p.get("reason") or _short(d.get("base_rate") or d.get("why_it_matters")
                                       if _no_view(d.get("variant_view")) else d.get("variant_view"), 50)
    plan = p.get("plan") or _short(d.get("plan"), 50)
    if d.get("guard"):                      # 程式改了動作：模型寫的操作已不適用
        plan = f"不動（{_short(d['guard'][0], 36)}）"
    change = p.get("change_mind") or _short(d.get("invalidation"), 40)

    lines = [title]
    if situation:
        lines.append(situation)
    if reason:
        lines.append(f"理由：{reason}")
    if plan:
        lines.append(f"操作：{plan}")
    if change:
        lines.append(f"改變主意：{change}")

    bits = []
    ev = d.get("ev_computed_pct")
    if ev is not None:
        bits.append(f"期望值 {ev:+.1f}%")
    if d.get("edge"):
        bits.append(f"edge {({'none': '無', 'weak': '弱', 'strong': '強'}).get(d['edge'], d['edge'])}")
    if d.get("confidence") is not None:
        bits.append(f"信心 {d['confidence']}")
    if d.get("price"):
        bits.append(f"${d['price']}")
    draft = d.get("draft_action")
    if draft and draft != d.get("action"):
        bits.append(f"草稿{ACTION_ZH.get(draft, draft)}→反方改{act}")
    if bits:
        lines.append("｜".join(bits))
    lines.append("完整推理：portal → 盤中戰情")
    return "\n".join(lines)


def _push(text: str) -> bool:
    """直接打 Telegram —— 使用者選擇盤中決策不受靜音時段限制（2026-11-12）。"""
    try:
        from backend.app.services.notification_config import telegram_config
        token, chat_id = telegram_config()
        if not token or not chat_id:
            return False
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": "true"},
                          timeout=15)
        return r.ok
    except Exception:
        return False


def _push_fallback(events: list[dict], reason: str) -> None:
    if not load_config().get("push"):
        return
    lines = [f"⚡ 盤中警報（規則版）", reason]
    lines += [f"• {e['summary']}" for e in events[:6]]
    _push("\n".join(lines))


# ── 給隔天晨報（war_room）用 ─────────────────────────────────────────────────

def render_overnight_section(hours: int = 20) -> list[str]:
    """昨夜盤中決策 + 收盤後的結果，讓戰情官延續（或修正）盤中的判斷，而不是失憶重來。"""
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = store.rows("SELECT * FROM decisions WHERE created_at>=? ORDER BY id", (since,))
    if not rows:
        return []
    try:
        from src.quotes import get_quotes
        q = get_quotes(sorted({r["ticker"] for r in rows if r["ticker"] != "MARKET"} | {"SPY"}))
    except Exception:
        q = {}
    spy_now = (q.get("SPY") or {}).get("price")
    L = ["## 🌙 昨夜盤中決策（你自己盤中值班時下的，今天要延續或明確修正）"]
    for r in rows:
        t = datetime.fromisoformat(r["created_at"]).astimezone(TPE).strftime("%H:%M")
        b = r.get("body") or {}
        line = f"- {t} {r['ticker']}｜{ACTION_ZH.get(r['action'], r['action'])}（{URGENCY_ZH.get(r['urgency'], '')}）｜{r['headline']}"
        now_px = (q.get(r["ticker"]) or {}).get("price")
        if now_px and r.get("price"):
            mv = (now_px / r["price"] - 1) * 100
            ex = mv - ((spy_now / r["spy_price"] - 1) * 100 if spy_now and r.get("spy_price") else 0)
            line += f"｜決策價 ${r['price']} → 收盤 ${now_px}（{mv:+.1f}%，扣 SPY {ex:+.1f}%）"
        L.append(line)
        if b.get("plan"):
            L.append(f"  操作：{b['plan']}")
    L.append("> 盤中決策不保證有執行；有沒有成交一律以「🔐 決策執行狀態」為準。")
    L.append("")
    return L
