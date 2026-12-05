#!/usr/bin/env python3
"""作者建議帳本 CLI（邏輯在 src/author_recs.py）。

盤後管線的「🧭 作者訊號」階段跑 `--bundle`：增量抽新筆記 → 刷新股價 → 重算報告 →
把新訊號／昨日出場寫進 morning_bundle，由 morning_push 併進合併晨報。

用法：
    uv run python scripts/author_recs.py                 # 增量抽取 + 重算報告（印摘要）
    uv run python scripts/author_recs.py --bundle        # 管線用：同上＋寫晨報段落
    uv run python scripts/author_recs.py --extract-only --limit 400   # 補抽（半夜跑）
    uv run python scripts/author_recs.py --report-only   # 不叫 claude，只重算
    uv run python scripts/author_recs.py --seed DIR [--seed-r2 DIR]   # 匯入一次性回測結果
    uv run python scripts/author_recs.py --dry-bundle    # 印晨報段落，不寫
"""
import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src import author_recs as ar  # noqa: E402


def _since_for_bundle() -> str:
    """晨報只列「上一次晨報之後」的新訊號：週二～週六看前一天，週一（台北）不跑管線。
    週二的晨報要涵蓋週六日寫的筆記，所以往回推到上一個管線日的隔天。"""
    today = date.today()
    back = 1
    while back < 7:
        prev = today - timedelta(days=back)
        if prev.weekday() in (1, 2, 3, 4, 5):      # 上一個管線日（台北週二～週六）
            break
        back += 1
    return (today - timedelta(days=back)).isoformat()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", action="store_true")
    ap.add_argument("--dry-bundle", action="store_true")
    ap.add_argument("--extract-only", action="store_true")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--seed")
    ap.add_argument("--seed-r2")
    ap.add_argument("--no-refresh-prices", action="store_true")
    a = ap.parse_args()

    if a.seed:
        n = ar.seed_from_scratch(Path(a.seed), Path(a.seed_r2) if a.seed_r2 else None)
        print(f"匯入 {n} 篇筆記")
        return 0

    if not a.report_only and not a.dry_bundle:
        try:
            res = ar.extract_new(limit=a.limit, model=a.model, verbose=True)
            print(f"抽取：新 {res['extracted']} 篇｜失敗 {len(res['failed'])}｜"
                  f"待抽 {res['pending']}｜具現化 {'on' if res['materialize'] else 'off'}")
            for f in res["failed"][:5]:
                print("  ✗", f)
        except Exception as e:  # noqa: BLE001  額度用罄：沿用舊抽取結果照算報告
            print(f"抽取中止：{e}")
    if a.extract_only:
        return 0

    if a.dry_bundle:
        rep = ar.load_report()
    else:
        rep = ar.build_report(refresh_prices=not a.no_refresh_prices)
    if not rep or "error" in (rep or {}):
        print("報告失敗：", (rep or {}).get("error"))
        return 1
    for s, v in rep["sources"].items():
        pf = v["portfolio"]
        print(f"{s}: 今年 {pf['ret']*100:+.1f}%｜年化 {pf['cagr']*100:+.1f}%｜回撤 {pf['max_dd']*100:.1f}%"
              f"｜Sharpe {pf['sharpe'] or 0:.2f}｜成交 {pf['taken']}/{pf['signals']}｜持倉 {len(v['open'])}")
    text = ar.render_bundle(rep, _since_for_bundle())
    if a.dry_bundle or not a.bundle:
        print("\n" + (text or "（今天沒有晨報段落）"))
        return 0
    if text:
        from scripts import morning_bundle  # noqa: PLC0415
        d = morning_bundle.morning_date()
        if morning_bundle.accepting(d):
            morning_bundle.save(d, "author_recs", text)
            print(f"已寫入晨報段落 {d}")
        else:
            print("晨報已送出或今天不是管線日，不寫段落")
    return 0


if __name__ == "__main__":
    sys.exit(main())
