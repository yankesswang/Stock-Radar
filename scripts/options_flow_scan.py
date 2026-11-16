"""選擇權大單掃描（持倉 + 觀察名單 + Mimi + 權值股），寫 data/options_flow/{交易日}.json。

平常由 backend 排程在台北 05:15（美股收盤後）自動跑；war_room 開場發現當天快照不在也會補跑。

    uv run python scripts/options_flow_scan.py              # 掃 universe，寫快照
    uv run python scripts/options_flow_scan.py --force      # 同交易日已有快照也覆寫
    uv run python scripts/options_flow_scan.py --ticker NVDA --ticker TSLA   # 只看、不寫
    uv run python scripts/options_flow_scan.py --status     # 最新快照摘要
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.options_flow import analyze_ticker, build_universe, fmt_money, load_snapshot, render_ticker_md, run_scan  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--ticker", action="append", help="只分析這幾檔並印出（不寫快照）")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args()

    if args.ticker:
        for t in args.ticker:
            r = analyze_ticker(t)
            if not r:
                print(f"{t.upper()}：CBOE 沒有這檔的選擇權資料")
                continue
            print(f"\n{t.upper()}｜交易日 {r['trade_date']}｜現價 {r['spot']}｜"
                  f"總權利金 {fmt_money(r['total_premium'])}｜P/C {r['pc_volume_ratio']}")
            print("\n".join(render_ticker_md(r, max_lines=10)))
        return

    if args.status:
        snap = load_snapshot()
        if not snap:
            print("尚無快照")
            return
        rows = sorted(snap["tickers"].values(), key=lambda r: -(r.get("flagged_premium") or 0))
        print(f"最新快照 {snap['trade_date']}（{snap['generated_at']}）｜{len(rows)} 檔｜"
              f"缺 {len(snap.get('missing', []))} 檔")
        for r in rows[:15]:
            if r.get("flags"):
                print(f"  {r['ticker']:6} {r['source'] or '':9} {r['insight']['headline']}")
        return

    u = build_universe()
    print(f"universe {len(u)} 檔")
    res = run_scan(u, force=args.force, workers=args.workers)
    print(res if not res.get("missing") else {**res, "missing": f"{len(res['missing'])} 檔"})


if __name__ == "__main__":
    main()
