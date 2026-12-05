#!/usr/bin/env python3
"""
合併晨報 —— 盤後管線的最後一段：把各階段落地在 morning_bundle 的文字組成「一則」推播。

順序：War Room 90 秒晨報 → 組合收盤一行 → 機會掃描 → 作者訊號 → 市場新聞 → 週末復盤（週六）
     → 夜間異常波動 → 完整性問題（只有不完整才列）。
細節（逐檔卡片、完整復盤、全部新聞）都在 portal，推播只放決策需要的。

用法：
    uv run python scripts/morning_push.py             # 組好就送（Telegram＋LINE 各一次）
    uv run python scripts/morning_push.py --dry-run   # 只印
    uv run python scripts/morning_push.py --force     # 已送過也再送
"""
import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts import morning_bundle  # noqa: E402

SEP = "\n\n━━━━━━━━━━\n\n"


def portfolio_lines() -> list[str]:
    """組合收盤：一個組合一行（總值｜今日損益｜累計｜現金）。
    取代以前 05:30 的「收盤通知」兩則長訊息（逐檔明細在 portal 持倉頁）。"""
    try:
        from backend.app.database import SessionLocal
        from backend.app.routers.portfolio import get_csv_portfolio
        db = SessionLocal()
        try:
            p = get_csv_portfolio(name=None, db=db)
        finally:
            db.close()
    except Exception as e:  # noqa: BLE001
        return [f"（組合資料讀取失敗：{e}）"]
    out = []
    for name in p.get("portfolio_names", []):
        pdata = p["portfolios"].get(name, {})
        s = pdata.get("summary", {})
        day = 0.0
        for h in pdata.get("holdings", []):
            mv, pct = h.get("market_value"), h.get("day_change_pct")
            if mv and pct is not None and pct > -100:
                day += float(mv) * float(pct) / (100 + float(pct))
        tv = float(s.get("total_value") or 0)
        day_pct = day / (tv - day) * 100 if tv - day else 0
        out.append(f"• {name}｜US${tv:,.0f}｜今日 {day:+,.0f}（{day_pct:+.2f}%）"
                   f"｜累計 {s.get('net_return_pct', 0):+.2f}%｜現金 {s.get('cash_pct', 0):.1f}%")
    return out


_TOP_HEADS = ("財報提醒（只含持倉）", "Portfolio 異常波動", "Valuation 追蹤異常波動")
_SUB_HEADS = ("上漲（依漲幅排序）", "下跌（依跌幅排序）")


def _merge_sections(text: str) -> str:
    """夜間每 5 分鐘一則的摘要（notifications._compose_digest）串起來會重複標題：
    同一個「大標／小標」併成一段，同一行只留一次。"""
    groups: dict[tuple[str, str], list[str]] = {}
    top, sub = "", ""
    for line in text.splitlines():
        t = line.strip()
        if not t:
            continue
        if t in _TOP_HEADS:
            top, sub = t, ""
        elif t in _SUB_HEADS:
            sub = t
        else:
            items = groups.setdefault((top, sub), [])
            if line not in items:
                items.append(line)
    out: list[str] = []
    last_top = None
    for (t, sb), items in groups.items():
        if t != last_top:
            if out:
                out.append("")
            if t:
                out.append(t)
            last_top = t
        if sb:
            out.append(sb)
        out.extend(items)
    return "\n".join(out)


def manifest_issue(d) -> str | None:
    fp = PROJECT_ROOT / "data" / "agent" / "manifest" / f"{d.isoformat()}.json"
    try:
        m = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if m.get("overall") == "success":
        return None
    from scripts.daily_manifest import render_manifest_telegram
    return render_manifest_telegram(m)


def compose(d) -> str | None:
    parts = morning_bundle.load(d)
    if not parts:
        return None
    blocks: list[str] = []
    if "war_room" in parts:
        blocks.append(parts["war_room"])
    else:
        blocks.append(f"☀️ 晨報 {d.isoformat()}\n⚠️ 今天的盤後復盤沒有產出（見下方完整性）")
    pl = portfolio_lines()
    if pl:
        blocks.append("📊 組合收盤\n" + "\n".join(pl))
    for key in ("market_scan", "author_recs", "market_news", "weekly"):
        if key in parts:
            blocks.append(parts[key])
    if "overnight" in parts:
        blocks.append("🌙 夜間異常波動／財報提醒\n" + _merge_sections(parts["overnight"]))
    issue = manifest_issue(d)
    if issue:
        blocks.append(issue)
    return SEP.join(blocks)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD（預設：這個早上）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    from datetime import date
    d = date.fromisoformat(args.date) if args.date else morning_bundle.morning_date()
    if morning_bundle.is_sent(d) and not args.force and not args.dry_run:
        print(f"[morning] {d} 已送過")
        return 0
    text = compose(d)
    if not text:
        print(f"[morning] {d} 沒有任何段落，不送")
        return 0
    if args.dry_run:
        print(text)
        print(f"\n[dry-run] {len(text)} 字")
        return 0

    from scripts.daily_analysis import send_line, send_telegram
    send_telegram(text)
    # LINE 免費額度有限：一天只送這一則（以前 War Room、機會掃描各送一則）
    send_line(text, important_report=True)
    morning_bundle.mark_sent(d)
    print(f"[morning] 已送出合併晨報（{len(text)} 字）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
