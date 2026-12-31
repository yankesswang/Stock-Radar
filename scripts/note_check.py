"""用 Stock-Radar 的資料查證並補充投資筆記（finance digest）。

  uv run python scripts/note_check.py --pending               # 近 3 天還沒查證的
  uv run python scripts/note_check.py --date 2026-12-22       # 某一天全部
  uv run python scripts/note_check.py --date 2026-12-22 --url ai-784 --force

邏輯在 src/analysis/note_check.py。模型走 GPU Control Center 的地端模型。
"""
import argparse
import fcntl
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.analysis import note_marks  # noqa: E402
from src.analysis.note_check import ask, CHECK_DIR, DIGEST_DIR, SourceDown, check_note, load_check  # noqa: E402

WAIT_SECONDS = 300


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="日報日期 YYYY-MM-DD")
    ap.add_argument("--url", help="只做網址含這段文字的筆記")
    ap.add_argument("--pending", action="store_true", help="近 --days 天還沒查證的")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--marks-only", action="store_true", help="只畫重點，不查證")
    ap.add_argument("--force", action="store_true", help="已查證過也重做")
    a = ap.parse_args()
    if not a.date and not a.pending:
        ap.error("要給 --date 或 --pending")
    # 排程每小時會叫一次，上一輪可能還在等 GPU：--pending 直接讓路，手動指定日期就等它跑完
    CHECK_DIR.mkdir(parents=True, exist_ok=True)
    lock = (CHECK_DIR / ".lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if a.pending else 0))
    except BlockingIOError:
        print("[note-check] 另一輪還在跑，這次略過")
        return 0
    since = (date.today() - timedelta(days=a.days)).isoformat()
    files = [DIGEST_DIR / f"{a.date}.json"] if a.date else sorted(
        (p for p in DIGEST_DIR.glob("20??-??-??.json") if p.stem >= since), reverse=True)
    failed, waits = 0, 6
    for path in files:      # 畫重點一篇只要幾秒，先全部做完再查證
        for item in json.loads(path.read_text(encoding="utf-8")).get("items") or []:
            if a.url and a.url not in (item.get("url") or ""):
                continue
            try:
                if (count := note_marks.mark_article(item, ask, force=a.force)) is not None:
                    print(f"[畫重點] {item.get('title', '')[:50]}：{count} 處", flush=True)
            except Exception as e:      # 沒寫檔，下一輪會再試
                failed += 1
                print(f"[畫重點] 失敗，下次再試：{type(e).__name__}: {e}", flush=True)
    if a.marks_only:
        return 1 if failed else 0
    for path in files:
        for item in json.loads(path.read_text(encoding="utf-8")).get("items") or []:
            if (a.url and a.url not in (item.get("url") or "")) or (not a.force and load_check(item)):
                continue
            t0 = time.monotonic()
            print(f"[note-check] {path.stem} {item.get('title', '')[:50]}", flush=True)
            try:
                while True:
                    try:
                        r = check_note(item, path.stem, log=lambda s: print(s, flush=True))
                        break
                    except SourceDown as e:     # 通常幾分鐘就解除；一直沒好就整輪停，再試只會限流更久
                        if waits <= 0:
                            print(f"  {e}，這輪先停，下次再試", flush=True)
                            return 1
                        waits -= 1
                        print(f"  {e}，{WAIT_SECONDS // 60} 分鐘後再試", flush=True)
                        time.sleep(WAIT_SECONDS)
                print(f"  完成：{len(r['tickers'])} 檔，{time.monotonic() - t0:.0f} 秒", flush=True)
            except Exception as e:      # 一篇失敗不擋其他篇；沒寫檔，下一輪會再試
                failed += 1
                print(f"  失敗，下次再試：{type(e).__name__}: {e}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
