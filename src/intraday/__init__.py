"""盤中戰情（intraday PM）：即時新聞 + 盤勢異常 → 事件 → 投資經理人 agent 決策 → 即時推播。

  news.py     新聞源（Yahoo Finance 個股 RSS、SEC 8-K 即時 feed）＋嚴重度分類
  market.py   盤勢快照：持倉/觀察名單報價、相對大盤與板塊的超額漲跌、σ、晨報觸發價/停損穿越
  triage.py   把新聞與盤勢變成「值得叫經理人起床」的事件（含冷卻與升級規則）
  agent.py    組資料包 → claude -p（agent/ 目錄、經理人人設）→ 解析決策 → 存檔 → Telegram
  store.py    SQLite（data/intraday/intraday.db）
  loop.py     一輪的編排 + 交易時段判斷；backend 的 intraday_loop 每幾分鐘叫一次
"""
