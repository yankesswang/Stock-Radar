# StockRadar — Claude Instructions

## Starting the App

Always use `./start.sh` from the project root to start both services:

```bash
./start.sh
```

- **Backend**: `http://localhost:6000` (FastAPI + uvicorn via `uv`)
- **Frontend**: `http://localhost:4000` (Vite + React)

Note: under Arthur.OS the whole stack is started by the root `start-all.sh` (owned by
launchd), and StockRadar is served through the gateway at `/stocks/`. Running this
`start.sh` standalone kills whatever holds :6000/:4000 and opens its own tunnel, so
don't run it while Arthur.OS is up.

## Testing Services

After any backend change, verify the service is working before telling the user it's done:

```bash
# Health check
curl -s http://localhost:6000/api/health

# Test a specific endpoint (replace AAPL / path as needed)
curl -s http://localhost:6000/api/stocks/AAPL/summary | python3 -m json.tool | head -40
```

If the backend isn't running, start it with:

```bash
uv run python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 6000 --reload
```

## Project Structure

```
stock-radar/
├── start.sh                      # Launch both services
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI app + router registration
│   │   ├── config.py             # Settings (ports, paths, DB URL)
│   │   ├── routers/              # One file per feature area
│   │   └── models.py / schemas.py
│   └── stock_valuation.db        # SQLite DB
├── frontend/
│   ├── vite.config.js            # Proxy: /api → localhost:6000
│   └── src/
│       ├── pages/                # Full page components
│       └── components/           # Shared UI components
└── data/                         # Scraped JSON/CSV data files
    ├── statistics/               # {TICKER}_statistics_{date}.json
    ├── forecast/detail/          # {TICKER}_forecast_{date}.json
    ├── financials/               # {TICKER}_ratios_{date}.csv
    └── pe/fullratio/             # {TICKER}_fullratio_pe_{date}.json
```

## Key Conventions

- **uv** is the package/runtime manager — use `uv run python` instead of `.venv/bin/python`
- The `.venv` in this project may have a broken shebang path; always prefer `uv run`
- Backend runs from the **project root** (`backend.app.main:app`), not from inside `backend/`
- New routers must be imported and registered in `backend/app/main.py`
- Frontend proxy is set in `frontend/vite.config.js` — backend port is **6000** (override with `STOCKS_BACKEND_PORT`)
- Frontend port is **4000**, and Vite sets `base: '/stocks/'` — so the app lives at
  `http://localhost:4000/stocks/` even on a direct connection (bare `/` just redirects).
  Don't remove that base: it is what makes asset and HMR-websocket URLs carry the
  `/stocks/` prefix so the Arthur.OS gateway can route them by path. Without it the
  gateway falls back to guessing from Referer/cookie and, on a miss, serves the portal's
  `index.html` as `text/html` with a 200 — the page renders blank with no error in any log.
- Routing uses wouter with a runtime `base` set in `frontend/src/main.jsx`, matching the
  Vite base. New routes need no change; never hardcode `/stocks` into a `<Link>`.

## 個股頁標頭與分頁列

`/stock/:ticker` 底下的主頁與 11 個子頁共用 `components/StockPageHeader.jsx`：麵包屑、
代號、估值狀態、公司名、產業／市值、現價，加兩層分頁列（群 → 切面）。分頁定義在
`components/stockTabsDef.js`（純資料，依「總覽 → 估值 → 基本面 → 市場 → 觀點」分群），
active 由網址推出（`activeStockTabKey`），不用各頁自己傳。

- 新增個股切面：在 `stockTabsDef.js` 加一筆（`path` 接在 `/stock/:ticker` 後面、
  `prefetch` 指向同一個 lazy 模組），頁面開頭放 `<StockPageHeader ticker={ticker} />`，
  頁面專屬的資料日／筆數放 `meta`、右側控制項放 `actions`、標題旁 badge 放 `chips`。
- 載入中／出錯用 `StockPageFallback`，標頭與分頁列照常在，只有內容區換成訊息。
- 標頭資料走 `useStockHeader`（模組層快取），切分頁時不會閃；主頁自己抓了估值歷史
  與現價，用 `info` / `price` 傳進去不再多打。
- 「三大財報」（`/financials`，SEC 三大表＋Non-GAAP＋補充欄位）與「營運分項」
  （`/metrics`，stockanalysis 爬的分項拆解＋SEC 分部門摘要）是兩個路由；舊的
  `/metrics?tab=income` 書籤由 StockMetrics 轉到 `/financials?tab=income`。
- 「新聞」是主頁區塊錨點（`#news`），不是路由；子頁點它會回主頁再捲過去。
- `GET /api/stocks/{t}/tabs`（`routers/tabs.py`）回每個切面有沒有資料與一句話結論
  （DCF／PE／分析師／同業四個合理價、AI 立場、財報筆記幾季）。分頁列靠它灰化與加
  角標，主頁的總覽列（`components/StockConclusions.jsx`）靠它畫格子。它只看檔案與
  DB，不觸發爬蟲、DCF 重算或 AI 生成；前端走 `useStockTabs` 五分鐘快取，AI 重新
  產生後要叫 `invalidateStockTabs`。

## 觀點層（Obsidian 投資筆記）

`src/analysis/vault_notes.py` 把使用者手寫的投資筆記變成 pipeline 看得到的東西：
ticker → 我的論點（進 war_room / market_scan 簡報），近 60 天提到的個股 → Stage-1
預篩 universe。war_room 開場會自己 refresh，正常不用手動跑。

vault 在 `~/Documents`，iCloud 的 `dataless` 佔位檔背景行程讀不到（`OSError(11)`，
不是 TCC 問題），所以一律讀 `~/.arthur-digest/vault_notes/vault-mirror` 鏡像。
背景撈不到的會留在 pending 並顯示在完整性 manifest；在終端機補跑：

```bash
uv run python scripts/sync_vault_notes.py            # 鏡像 + 重建索引
uv run python scripts/sync_vault_notes.py --status   # 只看現況
uv run python scripts/sync_vault_notes.py --force    # 改了 parser 後全部重抽
```

細節見 `docs/FLOW.md` 的「第一部分之三：觀點層」。

## 作者績效（Mimi／FOMO SOC 建議帳本＋紀律回測）

`src/author_recs.py`（邏輯）＋ `scripts/author_recs.py`（CLI／管線）＋
`backend/app/routers/author_recs.py`（`/api/author-recs/*`）＋ 前端 `/author-recs`（監控 → 作者績效）。

- **帳本**：掃 vault `投資/`、`Finance Digest/` 裡 2026 年起的 MimiVsJames（`深度會員/` 一律算 Mimi，
  因為 source 欄位寫法有五六種、有的沒寫）與 FOMO SOC 筆記，`claude -p` 精簡模式（sonnet）抽成
  `data/author-recs/notes/*.json`（一篇一檔）。增量靠 `state.json` 的 mtime:size。
  同一篇常存兩份（深度會員/ 與主題資料夾），`load_recs` 以 作者+日+代號+動作+進場 去重。
- **三種回測**：A 固定持有期 5/20/60 日與至今相對 SPY（看空／迴避反向計分）；B 單筆紀律交易
  （停損優先序：作者停損價 → 作者 % → 作者均線 → 預設 -8%，盤中觸價；目標停利；最長 20 日）；
  C 帳戶模擬（每筆 5%、最多 20 檔、同作者同代號不重複）。
- **帳戶模擬一律跑 30 種隨機排序**（`portfolio_mc`）：滿倉時跳過哪些訊號是運氣，實測 Mimi
  同一組參數今年報酬從 +6% 到 +33%。報告給 p10/p50/p90，曲線畫中位數那一次。**不要再用單一排序
  的數字下結論**（2026-12-05 第一次回測就因此把年化報成 55–63%，實際中位數約 +18%）。
- **兩個踩過的坑**：
  - DataFrame 空值是 NaN，而 NaN 是 truthy：`if rec.stop_pct:` 會在沒寫停損時算出 NaN 停損價、
    永不觸發。數值欄一律先過 `_f()`。JSON 輸出也要 `_clean_nan`，否則寫出非法的 `NaN`。
  - 持有天數要用**該檔自己的交易日**（`_series`）數，不能用全部代號合併的日曆——合併日曆含台股、
    日股交易日，美股的「20 天」會被縮短，目標價與時間出場都會錯。
- **管線**：`pipeline_state` 的 `author_recs` 階段（依賴 market_news，最遲 06:50），跑
  `scripts/author_recs.py --bundle`：增量抽取（每次最多 40 篇）→ 刷新股價 → 重算 → 新訊號與
  昨日停損停利寫進合併晨報「🧭 作者訊號」段。completeness 改為依賴它。

```bash
uv run python scripts/author_recs.py --report-only --no-refresh-prices   # 不叫 claude、不抓價，只重算
uv run python scripts/author_recs.py --dry-bundle                       # 看晨報段落
uv run python scripts/author_recs.py --extract-only --limit 400         # 大量補抽（排在半夜）
curl -s 'localhost:6000/api/author-recs/portfolio?horizons=short&use_stop=false' | jq '.sources[].portfolio.band'
```

### TradingAgents 第二意見（第三位「作者」）

TradingAgents（TauricResearch 0.7.x 的 Python 多代理人框架：分析師 → 多空辯論 → 交易員 → 風控 → 經理）
clone 在 `~/Projects/TradingAgents`，有自己的 **Python 3.12 venv**（它要 ≥3.11，stock-radar 是 3.10，裝不進來）。
upstream main 已改成 Node 產品，0.7.x 只剩維護，所以是本地 clone 加兩個本地檔案：

- `tradingagents/llm_clients/antigravity_client.py`：LLM 轉接層。`llm_provider="codex"` 走 `codex exec`
  （吃 `~/.codex` 的 ChatGPT 登入，read-only sandbox、ephemeral、ignore-user-config）；`"antigravity"` 走 `agy -p`。
  工具呼叫用 `--output-schema`／`--json-schema` 模擬；structured output 回 NotImplementedError 讓框架退回純文字。
  **Antigravity 預設不用**：Google FAQ 禁止把 agy 當「external agent loop 的 raw model proxy」，有停權風險。
- `stockradar_run.py`：跑指定代號、每檔寫 `data/trading-agents/{date}_{T}.json`（評等、經理決策、呼叫數、token）。

`scripts/trading_agents.py` 挑最近 4 天 Mimi／FOMO 的買進訊號（最多 `TA_MAX=3` 檔、略過台日港股與已跑過的），
子行程呼叫上面的 runner；`src/author_recs._ta_rows` 把評等轉成動作（Buy/Overweight→buy、Hold→hold、
Underweight→reduce、Sell→sell，REVIEW 不收）進帳本。管線階段 `trading_agents` 排在 morning_push 之後，不拖慢晨報。

## 決策反思記憶（TradingAgents 式）

`scripts/decision_lessons.py`：戰情官的決策結算後寫教訓，下次同一檔決策時餵回去（參考 TradingAgents
`memory/reflection.py`）。決策帳本原本只有統計（勝率、平均超額），這裡補「這一檔上次為什麼錯」。

- war_room 在算完決策帳本後呼叫 `settle_and_reflect`：取帳本 `track_record.rows`（觸發日起 5 交易日、
  相對同業 ETF 超額），**同一檔＋同一動作＋同一 ISO 週只寫一筆**（戰情官常連續幾天喊同一動作），
  維持類只收跑輸 ≥4% 的；一次 claude -p（精簡、無工具）最多寫 20 筆，存 `data/agent/lessons/lessons.jsonl`。
- 簡報「📚 過往決策教訓」：持倉＋未結決策標的的同檔教訓（每檔 2 筆）＋跨檔 |超額| 最大的 3 筆。
  **只給結算日 ≤ 分析日的教訓**（TradingAgents #1251：補跑歷史日期不能看到當時還不知道的結果）。
  SOP（`agent/CLAUDE.md` 硬規則 6）要求跟教訓衝突時在 thesis 說明。
- 盤中經理人證據包（`src/intraday/second_level.render_ticker`）也帶同檔最近 2 筆教訓。
- 失敗一律略過、不影響戰情官；額度鎖住時跳過，隔天補寫。

```bash
uv run python scripts/decision_lessons.py --show NVDA,AMD   # 看簡報段落
uv run python scripts/decision_lessons.py --max 40          # 用最新帳本補寫
```

作者績效的超額報酬也改為依交易所選基準（`.TW`→^TWII、`.T`→^N225、`.HK`→^HSI，其餘 SPY）。

## 投資問答（StockChat）

貼在畫面右緣正中的懸浮圓鈕（`components/StockChatDock.jsx`，設計沿用 FlightClaw 的
AI 助理）。在 App.jsx 只掛一次，**範圍由路由決定**：

| 在哪一頁 | 範圍 | 撈什麼 |
|---|---|---|
| `/stock/:ticker/*` | 那一檔 | 技術面 / 三大財報 / 分部門 / 同業 / 新聞 / 我的筆記與持倉 |
| 其他任何頁 | 大盤・總經 | 指數快照 / 利率匯率原物料 / 板塊 RS / 市場新聞 / 我的組合曝險 |
| 問句點名代號 | 那幾檔（上限 4） | 每檔各撈一份，prompt 裡照 ticker 分段 |
| 問句點名族群 | 那個產業分組（DB `industries`） | 成分股漲跌排行＋族群新聞（「資安股為什麼跌」） |

個股頁也能問大盤：`classify_intent` 看問句主詞 —— 只講大盤/總經/族群就**不撈這檔**
（`market`），同時拉回這檔（點名代號、「這檔」「它」）就兩邊都撈（`both`），
都沒有才是原本的逐檔問答（`stock`）。「毛利率」「黃金交叉」這類含大盤字眼的個股詞
由 `_NOT_MARKET_RE` 先濾掉；在個股頁只說「族群」指的是這檔所屬的那組。

問過的對話收在 `/qa`（`pages/QaLog.jsx`），**以 session 為單位**收合：一段對話一張卡、
標題是第一個問題，展開才看完整往返（追問離開上下文讀不懂，拆成單題列反而找不回
當時在想什麼）。後端是 `routers/stock_chat.py`：

- **資料區塊路由**：`STOCK_SECTIONS`（逐檔）與 `MARKET_SECTIONS`（大盤）兩張
  「關鍵字 → 資料來源」表。問題提到「毛利率」才撈財報、提到「殖利率」才撈總經；
  逐檔區塊每一塊都是一次外部抓取，所以不命中就不撈，大盤預設組則一律帶。
  加新資料源＝加一個 `SectionDef`（builder 回一段 markdown 或 None）。
- **代號辨識**：問句裡的候選代號拿 DB `stocks` 表驗證（純正則會把 PE / CEO 當股票），
  所以「nvda 跟 tsm 比一比」會自己變成兩檔的範圍。
- **續問走 `claude --resume`**：第一問把資料包送進去，之後只送新問題與這輪才點到的
  新區塊，脈絡由 claude 自己保存（`chat_sessions.claude_session_id`）。
- **串流**：`GET /api/stock-chat/stream?q=&ticker=` 是 SSE（EventSource 只能 GET，
  所以問題走 query string）。額度狀態共用 `scripts/lib/claude_guard.py` 的 state。
- **紀錄**：`chat_sessions`（`ticker` 欄是代號或 `MARKET`）/ `chat_messages`（`tickers`
  欄存那一輪實際點名哪幾檔）。`/log` 一列回一整段對話，篩選作用在整段：命中任何
  一則就進來，用 `ticker=NVDA` 也撈得到「在大盤對話裡問過 NVDA」的那段。

```bash
curl -s -X POST localhost:6000/api/stock-chat/ask -H 'Content-Type: application/json' \
  -d '{"question":"NVDA 跟 AMD 誰的估值比較合理？"}'        # 不帶 ticker = 大盤範圍
```

## 盤中戰情（即時新聞 → 經理人 agent 盤中決策）

`src/intraday/`（news / market / triage / agent / loop / store）＋ `backend/app/routers/intraday.py`。
前端 `/live`（分析 → 盤中戰情）。agent 人設在 `agent/intraday/manager.md`／`red_team.md`（摘自 `agent/CLAUDE.md` 的「⚡ 盤中事件 SOP」，**改 SOP 兩邊要同步**）。

流程（backend lifespan 的 `intraday_loop`，美東盤中每 10 分、盤前 04:00–09:30／盤後 16:00–20:00 每 30 分）：
報價快照（相對 SPY／板塊 ETF 的超額漲跌、σ、晨報觸發價／停損穿越）→ Yahoo 個股 RSS ＋ SEC 8-K 即時 feed
→ 規則分級 → 事件 → 預算內叫 `claude -p`（精簡模式、sonnet、走 claude_guard）→ 決策存
`data/intraday/intraday.db` → **Telegram 即時推播，不受靜音時段限制**（使用者 2026-11-12 選的）。
隔天 war_room 簡報有「🌙 昨夜盤中決策」＋收盤結果。

- **新聞嚴重度要過「主詞」檢查**：high 關鍵字前 80 字內要出現這檔的代號／公司名。否則「Nvidia Turmoil
  Lifts AMD」會讓 AMD 也重大。財報 preview／ahead of 不算財報；listicle 的「to buy」不算併購。
- **漲跌事件只在 REGULAR 盤**：盤前盤後 chart 端點的 change_percent 是前一個正規盤的，會把昨天的 +12%
  當成現在。晨報觸發價只算「收盤時還在另一邊、現在才穿越」的。
- 新聞事件只看 4 小時內發布的（首次啟動會一次收進一兩天存貨）；密集度用發布時間算。
- 權重用 `get_csv_portfolio`（跟 war_room 同源，Mom 不含台股帳戶）—— 自己從 CSV 算會跟晨報的 25% 判斷打架。
- **第二層思考**（2026-11-12，使用者：「看到什麼就做什麼不會賺錢」；晨報三類決策 30 日勝率都 47–48%、alpha 為負）：
  - 證據包 `src/intraday/second_level.py`（零 claude 成本）：event study（這檔 5 年來單日相對 SPY 同向同量級之後
    1/5/20 日超額報酬與延續機率）、事件前走勢與 52 週位置、分析師／放空／forward PE、決策帳本戰績。
    合理價偏離現價 3 倍以上不給（NVDA 拆股前 EPS 算出 $3006）。
  - 經理人必填 第一層反應 → 市場已定價 → 差異觀點 → 基準率 → 情境機率與價格 → edge（SOP 在 agent/CLAUDE.md）。
  - 兩階段：草稿交給沒工具的「🛡️ 反方審查」（風控長）維持／修改／推翻。
  - 程式守門 `apply_guards`：用情境重算期望值（不信模型自己算的）；edge=none 不准交易、動作與期望值方向
    矛盾就改成不動；停損與權重上限（`rule_based`）放行。
  - 推播 `push_worthy`：有 edge 的交易、硬規則、或「第一層會交易但第二層說別動」的反向提醒（當日漲跌 ≥3% 才推）；
    跟晨報同一個動作的重述不推。其餘只上 `/live`。
  - **推播格式要短**（2026-11-12 使用者嫌「太多太雜」）：標題＋狀況／理由／操作／改變主意四行＋一行數字，約 200 字。
    內容來自 agent JSON 的 `push` 摘要（每欄字數有限，反方審查要改成最終版）；沒有才從長欄位取第一句、切在逗號。
    共識、情境、反方全文、盤勢都只在 `/live`。
- **不重複推播**（2026-11-12 修，NVDA 同一個故事被推兩次）：同一檔 12 小時內已出現過的重大類別再來＝`followup`
  事件，只進資料包、不叫經理人；推播再過 `should_push`，同一檔 12 小時內推過的，只有動作改變、緊急度升高、
  或價格離上次推播 ≥3% 才再推（標題改成「⚡ 盤中更新｜…｜為什麼再推」），其餘只更新 `/live`。
- 跨行程鎖：`runs.status='running'`（15 分鐘內）就不再叫經理人；backend 跟手動 CLI 是不同行程。
- **只在大幅波動時叫經理人**（2026-11-14，使用者：不需要這麼劇烈的觀察）：重大新聞要配上股價反應
  （持股 ≥1.5σ 或 ≥3%；觀察名單 ≥2σ 且 ≥4%）才是 high；沒反應的存成 `urgency=low`，不叫人。
  之後同檔股價才動起來會出 `news_react` 事件，稍早的新聞當背景一起送（`triage.wake_set`）。新聞密集（cluster）同理。
- **省 token 的精簡模式**（2026-11-14，一次 ~$0.65、11/12–13 把 5 小時額度打爆 47 次）：`claude -p` 跑在
  `~/.arthur-intraday-cwd`（repo 外空目錄，不會往上載入 66KB 的兩份 CLAUDE.md）、`--setting-sources ""`、
  `--strict-mcp-config`、`--disable-slash-commands`、SOP 用 `--system-prompt` 帶入。固定開銷 63.8k → 8.1k token
  （反方審查 ~0.75k）。`--bare` 不能用（強制 API key、不讀 OAuth）。反方審查只在草稿有交易動作時跑。
- 預算：`data/intraday/config.json`（每日上限 8 次、非緊急間隔 20 分、一次最多 4 檔、max_turns 6），前端可開關經理人與推播。
  額度用罄／失敗會改推「規則版」警報，不讓事件無聲消失。

```bash
curl -s localhost:6000/api/intraday/status | jq
curl -s -X POST 'localhost:6000/api/intraday/run?agent=false'      # 只跑規則，看會產生什麼事件
curl -s -X POST localhost:6000/api/intraday/ask -H 'Content-Type: application/json' -d '{"ticker":"NVDA"}'
```

## 選擇權大單追蹤（options flow）

`src/options_flow.py`（邏輯）＋ `backend/app/routers/options_flow.py`（API／排程）＋
`scripts/options_flow_scan.py`（CLI）。前端：`/options-flow` 全 universe 排行（分析 → 選擇權大單），
個股「選擇權 IV」分頁頂端的大單卡（`components/OptionsFlowCard.jsx`）。

- **資料源是 CBOE delayed quotes**（`cdn-api.cboe.com/api/global/delayed_quotes/options/{T}.json`），
  一次請求整條鏈，不走 Yahoo crumb。**直接打 `cdn-api`**：`cdn.cboe.com` 會 307 轉址，每檔變兩次請求、
  更快撞限流。限流是 Cloudflare 浮動式（連發 ~40 次 429、鎖 ~60 秒、解開後又能連發數百次），
  降速沒用 —— 撞到就整個閘停 60 秒（`fetch_chain`）。全 universe ~175 檔約 4–5 分鐘。
- **它只有每口合約的當日累計，不是逐筆 tape**。權利金＝量 ×(H+L+last)/3×100；買賣方向是收盤
  最後一筆在 bid–ask 的位置，一律標「推估」。最可信的是**隔日 OI 確認**（`confirm_previous`）：
  前一交易日的大單今天 OI 增加 ≥ 當日量 50% ＝ 新倉。
- 排除：到期 <7 天（當沖 gamma）、深價內（|Δ|≥0.9 或價內 >25%，多是 box spread／融資，
  MU 曾一天灌 $1B 假權利金）。排序用訊號分數（新倉、主動成交加權；換倉、中間價減權），不是純權利金。
- universe ＝ 持倉 CSV ∪ watchlists.json ∪ Mimi 表 ∪ `CORE_TICKERS`。快照 `data/options_flow/{交易日}.json`，
  **同交易日不覆寫**（隔天盤前 OI 就變了，晚跑的 vol/OI 會錯）；排程先用 SPY 探交易日，已存在就整輪略過。
- 排程：backend scheduler_loop 每分鐘叫 `options_flow.scheduled_tick()`，台北 05:15 後跑一次。
  war_room（05:30）只讀快照、加「🐋 選擇權大單（持倉）」區塊；StockChat 問到選擇權／大單／put／call 會帶
  `options_flow`（個股即時）或 `market_options_flow`（全掃描排行）。
- 改 `src/options_flow.py` 時 uvicorn `--reload` 會殺掉跑到一半的背景掃描，改完再觸發一次。

```bash
uv run python scripts/options_flow_scan.py --ticker NVDA     # 只看、不寫
uv run python scripts/options_flow_scan.py --status          # 最新快照排行
curl -X POST 'localhost:6000/api/options-flow/scan?force=true'
curl -s localhost:6000/api/options-flow/ticker/NVDA | jq .insight
```

## 掃描 universe（兩層）

Stage-1 預篩掃的不再只是手寫名單。`opportunity_scanner.build_universe()` 回
`(tickers, {ticker: tier})` 兩層：

| tier | 來源 | 檔數 |
|---|---|---|
| `curated` | `src/config.STOCK_LIST`（29 個主題桶 594 檔）∪ Mimi ∪ 近 60 天筆記 | ~660 |
| `discovery` | `src/analysis/discovery_universe.py` —— 全美股過三道門檻 | ~1,275 |

發現層在簡報標 `🔍未研究`、War Room 卡片標 `NEW NAME`，同分排在 curated 後面，
但 top N 有 25% 保障名額（`DISCOVERY_QUOTA`），否則會被滿分並列的 curated 整批擠掉。

```bash
uv run python scripts/refresh_discovery_universe.py --status   # 看門檻與漏斗
uv run python scripts/refresh_discovery_universe.py            # 立刻重建（~160s）
```

快取 `data/universe/discovery.json` 7 天過期後掃描會自己重抓，不用另外排程。

**加新股票到 `STOCK_LIST` 前先驗報價** —— 併購/改名/私有化很常見（檔案裡的註解記了
一串）。`yf.Ticker(t).history(period='1mo')` 空的就是死代號，但要用
`portfolio.chart._fetch_yahoo_chart_df` 再確認一次：yfinance 偶爾會對活著的股票回空。

**別用 `yf.Ticker().info` 做批次**：它走 crumb 端點，掃幾百檔就整個 session 被封
（`YFRateLimitError`），降到一秒一發也一樣。要市值/成交額/分析師覆蓋分別走 Nasdaq
screener、Yahoo v8 chart、stockanalysis.com（見 `discovery_universe.py` 模組說明）。

## Data Scrapers

Run scrapers from the project root:

```bash
uv run python scripts/scrape_fullratio_pe.py --ticker AAPL
uv run python scripts/scrape_ratios.py --ticker AAPL
uv run python scripts/scrape_fullratio_pe.py --all --missing --workers 2   # 只補還沒有 PE 歷史檔的
```

**PE 資料缺漏的三種來源**（2026-09 查過一輪）：

- `metrics.pe` 空：ratios 頁只取「Current」欄，歷年全虧、只有 TTM 轉正的公司（BE、MDB、
  SYM…）那張表整列 `PE Ratio` 不出現；EPS／淨利／營收也根本不在那張表。現在
  `save_statistics` 存完會用 statistics（id 與 `RATIO_KEY_MAP` 同一套）補 metrics 最新列的
  空欄，只補 None。`src.db_service.backfill_metrics_from_statistics()` 可全庫重補。
  補完仍空的＝`eps < 0` 真虧損，不是漏抓。
- PE 歷史分頁空：它讀 `data/pe/fullratio/*.json`，不讀 DB。每週排程以前只存中位數、
  把歷史丟掉，所以要 `write_json`。沒有歷史列（yfinance 後備）就不寫檔。
  fullratio 本身沒資料的：從未獲利的（ACHR、ASTS…）、REIT（看 P/FFO）、ETF。
- 從 `STOCK_LIST` 拿掉的代號（多半被併購下市）留在 DB 裡、快照停在拿掉那天，
  排程不會再更新它們。

**趨勢線：門檻要用絕對尺度，不要用「佔全圖比例」**（`backend/app/trendlines.py`，2026-09-23 修）。
原本 pivot 窗格、min_span、span_score、recency 全都跟 n 成正比，結果圖拉得越長對近期結構
越瞎：AMZN 5 年日線 w=14，8/28 與 9/21 兩個較低高點連 pivot 都不算，那條兩個月的下降壓力線
**根本沒被當成候選**；就算生得出來，34 根的跨度在 5 年圖上 span_score 只有 0.06（1 年圖上是
0.30），三個名額會被 10~18% 之外的長期上升線佔滿。前端預設就是 5y，所以使用者看到的正是
最瞎的那一張。現在：

- `multi_scale_pivots()` = 結構窗格 ∪ 最近半年的小窗格（`SWING_W=5`）pivot。
- `min_span` 封頂 25 根；`span_score` 以 `ppy*0.5` 飽和；`recency` 以 `ppy*0.35` 衰減（週線月線同樣適用）。
- 選線保留一個名額給離現價最近的線 —— 純照分數排會讓「價格正踩著的那條」被擠掉（實測 40 張圖有 16 張如此）。

**錨點不要只准用 pivot**（同一輪修的第二件事）。候選線只從「pivot 兩兩配對」產生，而
pivot 是某個窗格下的局部極值 —— 一段急跌裡真正撐住線的那幾根往往不是極值。結果畫出來的
是「頭尾相連的弦」：AMZN 8/3→9/21 那條只碰到兩個端點，中間三個高點分別在線下方 11.0、
4.2、6.5 元。窮舉所有 K 棒配對找得到平均浮空 5.17 的線，錨點 8/10 與 8/28 兩根都不是 pivot。

`_fit_side` 內的 `_refine()`：選完線之後，把兩個錨點各往旁邊挪幾根做局部搜尋
（座標下降，不是 (2r+1)² 網格 —— 目標函數夠平滑，評估次數 169→39，5 年圖 90ms→41ms）。
只在「觸及更多、或同樣觸及但更貼」時才換，而且**不准拿已破的線換掉未破的**。
候選評估抽成 `_evaluate(a, b)` 給兩邊共用，新增 `float_atr` 欄位量貼合度。

全域窮舉是 O(n²)（5 年圖 150 萬組）所以不可行；局部搜尋成本固定，而且只對「選中的」
那幾條做 —— refine 改的是「線畫在哪」不是「哪條線重要」。regime 那條路傳 `refine=False`
（它只讀 bounce，不需要精確錨點）。

量測（40 張圖）：線浮在高/低點上方的平均距離 4.71→3.00 ATR、每條線平均觸及 3.62→5.46 次。

**兩個不要踩的耦合**：

1. 形態辨識（`_alternating` → `_reversal_patterns`）**不要**吃多尺度 pivot。頭肩、雙頂是對某個
   尺度的主張，把 5 根的擺動跟 14 根的結構混成一條 zig-zag，認出來的形態不對應任何尺度
   （實測 20 張圖有 7 張形態整個換掉）。
2. `trend_regime` 的 `bounce_atr` 跟線的長度高度相關（700 根的線當然比 34 根彈得遠），所以它
   必須用固定的證據基礎算，不能跟著顯示用的選線政策跑。拿多尺度那份去餵，NVDA 五年線會被
   判成「不趨勢」（40→26 分），形態層跟著整個消失。現在 regime 另外跑一次結構尺度的 `_fit_side`。

代價是 5y 單次計算 14ms → 29ms（多一次 fit）。改完 40 張圖的量測：最近「未破」線距現價
1.97%→1.19%、同檔跨週期最大分歧 2.16%→0.56%。

**現價不要從 DB 直接讀**（2026-09-22 修）：`valuations.current_price` / `metrics.current_price`
都來自每週那輪比率表爬蟲抄的 stockanalysis「Last Close Price」，不是報價。爬蟲排在台北
凌晨、也就是美股盤中，所以那個價最好也落後一個交易日，最壞停一整週（查到的時候 AAPL
的 9/19–9/21 三筆快照都還掛著 9/3 的收盤，落後 12 個交易日；20 檔抽樣有 9 檔差超過 1%）。
`valuation_status` / `valuation_diff_pct` 是拿它跟合理價比出來的，價一舊高估／低估跟著錯。

- **日線收盤後好幾個小時才結算**（2026-09-23 查到的第二個坑）：當天那根 K 棒會帶著
  成交量、但 `close` 是 `null`/`NaN`。所以 `history(...)["Close"].dropna().iloc[-1]`、
  `yf.download` 之類「取最後一根非空日線」的寫法，在台北的早上拿到的都還是**前一天**
  的價。同一時間 `meta.regularMarketPrice` 已經是正確的當日收盤了。
  → 要現價就不要從日線推，看 `regularMarketPrice`。
- 報價一律走 `src/quotes.py`（`get_quotes` / `get_price`）：以 Yahoo chart 端點的
  `meta.regularMarketPrice` 為準，日線只用來取前一日收盤算漲跌；2 分鐘快取、`.TW` 換匯、
  失敗退避重試。chart 端點不走 cookie/crumb，所以不吃 yfinance 那套 `YFRateLimitError`
  限流（`.info`、`.history()`、`option_chain()` 都會被擋）。yfinance 只留作後備。
- **估值列的現價有兩個寫入者，兩個都要是即時價**：`refresh_prices.py`（每天 05:30 更新
  最新快照）以及 `src/db_service.recompute_all_valuations`（每日報告會呼叫，用「每檔最新的
  metrics/forecast/PE」重建**當天整批**估值列）。後者以前讀 `metric.current_price`，等於
  每天早上把前者寫好的正確價蓋回成週更爬蟲的舊價 —— 2026-09-23 查到 9/23 的快照是
  336.13（9/18 收盤），比 9/22 那筆 338.98 還舊，就是這條路徑。
- `scripts/refresh_prices.py` 每天 05:30 由 backend 排程跑，把每檔最新一筆估值快照的
  現價換成真收盤價並重算高估／低估。只動價格與價格衍生的四個欄位，不碰 EPS、
  PE 中位數、合理價，也不改歷史快照。抓不到報價的（下市、改名）保留原值不歸零。
- DCF 的現價也是即時報價，且快取檔的現價跟實際差超過 1% 就整份重算
  （`MAX_PRICE_DRIFT_PCT`）—— 上漲空間、三情境軸、反推估值彼此相關，補一半會自相矛盾。

```bash
uv run python scripts/refresh_prices.py --dry-run          # 只印會改什麼
curl -X POST localhost:6000/api/scheduler/prices/run       # 手動插隊
curl -s localhost:6000/api/scheduler/status | jq .prices
```

**分析師預估一樣是讀檔**：預估頁、DCF 輸入（`dcf_inputs.py`）、摘要、產業比較、
上修下修追蹤（`analyst_revisions.py`，靠每週一個檔排出時間序列）都讀
`data/forecast/detail/*.json`，不讀 DB 的 `forecasts` 表。每週排程以前只 `save_to_db`，
2026-09 查到 350 檔整頁空白（DB 其實有成長率）、其餘停在 7/8 月。補抓：

```bash
uv run python scripts/scrape_forecast.py --all --stale-days 7 --workers 2   # 沒檔或超過 7 天的
```

**PE 中位數合理價的防呆**（`src/db_service.compute_valuation`，`backend/load_data.py` 只是轉接）：

- 外國公司的分析師 EPS 是財報幣別、可能還是每股普通股。`eps_usd_factor` 乘上匯率 × ADS
  比例：幣別取預估 JSON 的 `financial_currency` → SEC 單位；ADS 比例在 {1, `ADS_SHARES[t]`}
  之間，用 stockanalysis 的美元 Forward PE 反推來選。新增 ADR 到清單要順手加 `ADS_SHARES`。
- 5 年中位 PE > 3 × Forward PE（GAAP 歷史對 non-GAAP 預估、剛轉盈），或今年度 EPS 跟
  Forward PE 反推的差兩倍以上（一次性損益）→ 不產生合理價。
- 算不出來存 `None`，不存 0（下游有人用 `is not None` 判斷）。

**財務比率頁的「Profitability」區**：stockanalysis 的 ratios 頁沒有利潤率（在損益表頁），
所以 `routers/ratios.py` 另外組這一區，每格依序取 損益表 CSV → SEC `financial_derived`
（只有 FY 欄）→ statistics（只補 Current）。只有 Current 有值＝那檔還沒有損益表 CSV，
也沒有 SEC 資料。清單加新股後要跑：

```bash
uv run python scripts/earnings/resolve_ciks.py                 # stocks 表 → stock_cik
uv run python scripts/earnings/fetch_financials.py --missing   # 只抓還沒有 SEC 三大表的
uv run python scripts/earnings/derive_metrics.py               # 重算 financial_derived
```

損益表 / 現金流量表（`{T}_income_*.csv`、`{T}_cashflow_*.csv`）不要手動全量跑 ——
它們跟 statistics 一樣掛在 backend 的 rolling top-up 上（每天 04:00，一批 15 檔，
跑完順手重算那批的 DCF）。要插隊補抓或看新鮮度：

```bash
curl -X POST 'localhost:6000/api/scheduler/statements/run?limit=40'
curl -s localhost:6000/api/scheduler/status | jq .statements
```

這兩張表是 DCF 的常態化 FCF margin、利息還原、股數漂移、歷史 EV/FCF 退出倍數的
唯一來源；沒有的話模型會退回單點 spot 值，並在 `confidence` 裡扣分。方法論看
`docs/DCF_README.md`。

## 主題系統（亮 / 暗 / 跟隨系統）

做法與 alpha_note 一致（見 `alpha_note/server/static/theme.js`）：

| 偏好 | 行為 |
|------|------|
| `light` | **預設**。即使系統是暗色也維持亮色 —— 使用者的選擇要蓋過系統 |
| `dark` | 強制暗色 |
| `system` | 才跟隨 `prefers-color-scheme`，並即時反應系統切換 |

- 偏好存在 `localStorage['stockradar.theme']`；同時開多個分頁靠 `storage` 事件同步。
- 實際套用的是 `<html data-theme="light|dark">`。**CSS 只看這個屬性，不准直接寫
  `@media (prefers-color-scheme)`** —— 寫了就會蓋不掉使用者的選擇。Tailwind 的 `dark:`
  變體也綁在同一個屬性（`tailwind.config.js` 的 `darkMode: ['selector', '[data-theme="dark"]']`）。
- 防閃白：`frontend/index.html` 的 `<head>` inline 一段同樣的讀取邏輯，在任何 CSS/JS 之前套好。
  改 `src/theme.js` 的 key 或 resolve 規則時，index.html 那段要一起改。
- 切換鈕：`components/ThemeToggle.jsx`（Navbar 桌機在 Add 左邊、手機在漢堡鈕左邊），
  點一下循環「亮 → 暗 → 跟隨系統」。元件要讀主題用 `useTheme()`（`src/useTheme.js`）。

**暗色是「純新增覆寫」**：`index.css` 亮色規則沒改，暗色全部寫在檔尾的
`:root[data-theme="dark"]` 區塊，只重定義 token。所以亮色跟以前完全一樣，暗色出問題也只會
影響暗色。改暗色時請維持這個做法；元件裡新增顏色一律走 `var(--…)` token，不要寫死
`bg-white` / `text-[#0052ff]`（品牌藍在近黑底上只有 2.9:1，暗色下 `--accent-cyan` 會提亮成 `#4f83ff`）。

- K 線圖（lightweight-charts）畫在 canvas 上不吃 CSS 變數，`PriceChartPanel` 在建圖時讀
  `--chart-*` token、主題切換時再 `applyOptions` 一次。亮色下維持原本的深色圖面。
- War Room / 盤後復盤 / AttentionPositions 走 `components/opsTheme.js` 的獨立暗色終端機調色盤，
  **刻意不跟主題走**，兩種主題下都是深色。
