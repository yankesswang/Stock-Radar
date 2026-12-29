"""長片（40 分鐘以上）的「30 秒看懂」是新版還是舊版。

digital_KOL 的 market_brief.py 在 2026-12-28 為長片加了新格式（4–6 條重點＋另一面）；
之前的長片是 3 條重點，或更早沒有盤勢欄位的寫法。短片格式沒變，不分新舊。
"""
LONG_SECONDS = 40 * 60      # 與 digital_KOL market_brief.OUTLOOK_SECONDS 一致


def brief_version(note: dict) -> str | None:
    """'new'、'old'，短片回 None。"""
    tldr = note.get("tldr") or {}
    if tldr.get("另一面") or (note.get("market") and len(tldr.get("核心重點") or []) >= 4):
        return "new"
    return "old" if (note.get("duration_sec") or 0) >= LONG_SECONDS else None
