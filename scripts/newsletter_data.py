#!/usr/bin/env python3
"""替電子報準備三份資料：市場新聞、機會掃描、持倉現況，寫到 data/agent/newsletter/{日期}.json。

跟 newsletter.py 分開，因為這裡要用到專案套件，而且掃描要好幾分鐘。
模型只負責挑新聞和寫摘要，走 GCC；其他都是程式算的。市場新聞的提示詞裡沒有持股，
因為那封信可能轉寄給別人。

用法：uv run --no-sync python scripts/newsletter_data.py [--only news scan holdings] [--force]
"""
import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 挑新聞用 GCC 上常駐的模型，早上寄信前才不會卡在換模型的隊伍裡
os.environ.setdefault("NOTE_CHECK_MODEL", "lmstudio:qwen4-35b-a3b")
os.environ.setdefault("GCC_SLA", "interactive")

TZ = ZoneInfo("Asia/Taipei")
OUT = ROOT / "data/agent/newsletter"
NEWS_HOURS = 30
EARNINGS_DAYS = 45
MAX_OPPORTUNITIES = 6
BODY_CHARS = 5000
MAX_POINT = 60  # 含英文專名，所以比要求模型的 35 字寬
# 公開的摘要源。要有內文或導言才寫得出摘要，Google News 只給標題所以不用
FEEDS = [("大盤", "CNBC", "https://www.cnbc.com/id/100003114/device/rss/rss.html"),
         ("大盤", "CNBC", "https://www.cnbc.com/id/10000664/device/rss/rss.html"),
         ("大盤", "CNBC", "https://www.cnbc.com/id/20409666/device/rss/rss.html"),
         ("宏觀", "CNBC", "https://www.cnbc.com/id/20910258/device/rss/rss.html"),
         ("科技", "CNBC", "https://www.cnbc.com/id/19854910/device/rss/rss.html"),
         ("大盤", "WSJ", "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain")]
WORDS = dict(zip("one two three four five six seven eight nine ten eleven twelve".split(), range(1, 13)))
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
# 機會清單是找做多標的；同時破位的訊號互相矛盾，Mimi 進場區是私人策略，都不放
SKIP_SETUPS = {"breakdown_short", "mimi_entry"}

RULES = """title 忠實翻譯標題的意思，「未成功、據報導、擬、可能、消息人士」這類限定詞一定要保留。
只能根據標題寫，標題沒有的數字、原因、細節都不要補，也不要給買賣建議。
同一件事只留一則，refs 列出所有相關編號。每則只講一件事，不要用分號合併兩則新聞，title 35 字以內。喊價稿、個股推薦稿、跟主題無關的都略過。
全程使用臺灣繁體中文與臺灣用語（升息、晶片、駭客、殖利率），不可出現簡體字，只有公司與產品名可留英文，其他都要翻（Gold 寫黃金）。只輸出 JSON。"""
MARKET_SYS = f"""你是市場新聞編輯，從標題清單挑出今天影響美股大盤、利率、科技與 AI 產業的大事。
{RULES}
格式：{{"items":[{{"title":"一句話講發生什麼","refs":[1,2]}}]}}
5 到 7 則，最重要的放前面。"""
SUMMARY_SYS = """你替忙碌的投資人摘要一則英文新聞，只能用給你的內文，內文沒有的數字、原因、評論都不要寫。
points 是 2 到 3 個重點，每個 15 到 35 字、只講一件事、句尾不加句號，不要重複標題。依序挑：關鍵數字、原因、內文提到的影響。
內文只有一兩句時給 1 個重點就好，不要加「顯示、可關注、後續」這類自己的評論。數字照內文寫，不要自己換算比例。
「據報導、預計、可能」要保留。全程使用臺灣繁體中文與臺灣用語，只有公司、產品、人名可留英文，不給買賣建議。
title 是 30 字以內的中文標題，一句話講發生什麼。只輸出 JSON：{"title":"...","points":["...","..."]}"""
HOLDING_SYS = f"""你是市場新聞編輯，下面是幾檔股票的新聞標題，挑出真的跟公司營運、產業或股價異動有關的。
{RULES}
格式：{{"items":[{{"ticker":"代號","title":"一句話講發生什麼","refs":[1]}}]}}
最多 6 則，沒有大事就少給。"""


# 模型偶爾漏出幾個簡體字，常見的直接轉；不在表裡的由 simplified() 擋下
TO_TRADITIONAL = str.maketrans(
    "确进这个们会时发为国对说过还来开关动产业务资报价涨预计应该经济华东车电话认识让给从后与无数据网络长间问题现实际决议总统学机构",
    "確進這個們會時發為國對說過還來開關動產業務資報價漲預計應該經濟華東車電話認識讓給從後與無數據網絡長間問題現實際決議總統學機構")


def polish(text):
    return str(text or "").translate(TO_TRADITIONAL).replace("加息", "升息").replace("披露", "揭露")


def simplified(text):
    """Big5 編不出來的漢字，幾乎都是簡體。"""
    found = set()
    for char in text:
        if "\u4e00" <= char <= "\u9fff":
            try:
                char.encode("big5")
            except UnicodeEncodeError:
                found.add(char)
    return "".join(sorted(found))


def numbers(text):
    """只留有效數字，「$6.9 billion」和「69 億」才對得起來。"""
    return {re.sub(r"\D", "", n).strip("0") for n in re.findall(r"\d[\d,.]*", text)} - {""}


UNITS = {"thousand": 1e3, "k": 1e3, "million": 1e6, "mn": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "b": 1e9,
         "trillion": 1e12, "tn": 1e12, "萬": 1e4, "億": 1e8, "兆": 1e12, "": 1}


def amounts(text, units):
    """[(原字串, 換算後的值)]"""
    found = re.findall(rf"(\d[\d,]*(?:\.\d+)?)[\s-]*({units})", text, re.I)
    return [(n + u, float(n.replace(",", "")) * UNITS[u.lower()]) for n, u in found]


def wrong_scale(text, source):
    """「300,750 thousand」寫成「30.075 億」：數字對、量級錯。"""
    real = [v for _, v in amounts(source, r"(?:thousand|million|billion|trillion|mn|bn|tn|[kmb])\b|")]
    return {raw for raw, v in amounts(text, "萬|億|兆") if not any(abs(v - r) <= 0.01 * v for r in real)}


def unsupported(text, sources):
    """原文裡找不到的數字與英文專名，加上簡體字。模型會自己補公司、產品和數字。"""
    source = " ".join(sources)
    known = {w.lower() for w in re.findall(r"[A-Za-z]{2,}", source)}
    source += " " + " ".join(str(n) for word, n in WORDS.items() if word in known)
    source += " " + " ".join(str(i) for i, m in enumerate(MONTHS, 1) if any(w.startswith(m) for w in known))
    if "federal" in known:
        known |= {"fed", "fomc"}
    names = {w for w in re.findall(r"[A-Za-z]{2,}", text) if w.lower() not in known}
    names |= set(re.findall(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])", text))  # 小寫英文是沒翻譯的一般字
    figures = {n for n in re.findall(r"\d[\d,.]*", text) if numbers(n) - numbers(source)}
    return sorted(names | figures | wrong_scale(text, " ".join(sources)) | set(simplified(text)))


def feed_items():
    from email.utils import parsedate_to_datetime
    from xml.etree import ElementTree

    import requests

    def fetch(feed):
        bucket, source, url = feed
        try:
            reply = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            reply.raise_for_status()
            return [{"title": (x.findtext("title") or "").strip(), "url": (x.findtext("link") or "").strip(),
                     "lead": re.sub(r"<[^>]+>", "", x.findtext("description") or "").strip(),
                     "at": parsedate_to_datetime(x.findtext("pubDate")), "bucket": bucket, "source": source}
                    for x in ElementTree.fromstring(reply.content).iter("item") if x.findtext("pubDate")]
        except (requests.RequestException, ElementTree.ParseError, ValueError) as exc:
            print(f"{url} 讀取失敗（{type(exc).__name__}）", file=sys.stderr)
            return []

    since = datetime.now(TZ) - timedelta(hours=NEWS_HOURS)
    unique = {}
    with ThreadPoolExecutor(6) as pool:
        for items in pool.map(fetch, FEEDS):
            for x in items:
                if x["title"] and x["lead"] and x["at"] >= since and x["url"].startswith("https://"):
                    unique.setdefault(x["title"], x)
    return [{**x, "idx": i} for i, x in enumerate(unique.values(), 1)]


def body_of(item):
    """CNBC 的內文；其他來源要付費，只用摘要源給的導言。"""
    import requests
    if item["source"] != "CNBC":
        return ""
    try:
        page = requests.get(item["url"], headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        page.raise_for_status()
    except requests.RequestException:
        return ""
    groups = re.findall(r'<div class="group">(.*?)</div>', page.text, re.S)
    text = " ".join(p for g in groups for p in re.findall(r"<p>(.*?)</p>", g, re.S))
    return unescape(re.sub(r"<[^>]+>", "", text))[:BODY_CHARS]


def summarize(item):
    """讀內文寫摘要；三次都通不過核對就只留合格的重點，或只留標題。"""
    from src.analysis.note_check import ask
    source = f"{item['original']}\n{item['lead']}\n{body_of(item)}"
    note, best = "", item
    for _ in range(3):
        try:
            reply = ask(SUMMARY_SYS, source + note, 700)
            title = polish(reply.get("title"))
            points = [polish(x).strip().rstrip("。") for x in reply.get("points") or [] if x][:3]
        except (RuntimeError, AttributeError, TypeError):
            break
        bad = unsupported(" ".join([title, *points]), [source])
        long = any(len(x) > MAX_POINT for x in points)
        if title and points and not bad and not long:
            return {**item, "title": title, "points": points}
        # 留下這次合格的重點，三次都不完美時還有東西可用
        usable = [x for x in points if len(x) <= MAX_POINT and not unsupported(x, [source])]
        if len(usable) > len(best.get("points", [])):
            best = {**item, "points": usable}
        print(f"摘要重寫：{item['original'][:40]} → {'、'.join(bad) or '太長'}")
        note = ((f"\n\n上次用了內文沒有的字：{'、'.join(bad)}。這次不要出現，數字和專名照內文寫。" if bad else "")
                + ("\n\n上次的重點太長。每個重點只講一件事，35 字以內。" if long else ""))
    return best


def curate(system, pool):
    from src.analysis.note_check import ask
    lines = "\n".join(f"[{x['idx']}] {x['bucket']}｜{x['title']}（{x['source']}）" for x in pool)
    # 清單放在前面、語言要求放最後，小模型比較不會跟著素材寫成簡體
    reply = ask(system, f"{lines}\n\n請用臺灣繁體中文輸出 JSON。", 3000)
    if bad := simplified(json.dumps(reply, ensure_ascii=False)):
        reply = ask(system, f"{lines}\n\n請用臺灣繁體中文輸出 JSON。上次用了簡體字「{bad}」，這次不可以。", 3000)
    if not isinstance(reply, dict):
        raise ValueError("模型回的不是物件")
    by_id = {x["idx"]: x for x in pool}
    items = []
    for x in reply.get("items") or []:
        x["title"] = polish(x.get("title"))
        refs = [by_id[r] for r in x.get("refs") or [] if r in by_id]
        if refs and x.get("title"):  # 沒有出處的不收
            good = not unsupported(x["title"], [f"{ref['title']} {ref.get('lead', '')}" for ref in refs])
            items.append({"title": x["title"] if good else refs[0]["title"], "url": refs[0]["url"],
                          "original": refs[0]["title"], "lead": refs[0].get("lead", ""), "source": refs[0]["source"], "ticker": refs[0]["bucket"]})
    return items


def news():
    from scripts.market_news import collect_headlines, load_universe, resolve_names, ticker_spec
    held, _ = load_universe(30)
    names = resolve_names([h["ticker"] for h in held], {h["ticker"]: h.get("company_name", "") for h in held})
    pool = collect_headlines([ticker_spec(t, n) for t, n in names.items()], NEWS_HOURS)
    own = [x for x in pool if x["kind"] != "market"]
    market = feed_items()
    with ThreadPoolExecutor(4) as workers:
        chosen = list(workers.map(summarize, curate(MARKET_SYS, market))) if market else []
    return {"market_news": chosen,
            "holding_news": curate(HOLDING_SYS, own) if own else []}


def reasons(o):
    """把掃描訊號翻成一眼看得懂的話。"""
    k, setups, out = o["key_numbers"], o["setups"], []
    if "momentum_breakout" in setups:
        out.append(f"放量突破 ${k['breakouts'][0]['price']:,.2f}")
    if "rs_leader" in setups:
        out.append("強勢股拉回" + (f"，近一月贏大盤 {k['rs_1m']:.0f}%" if k.get("rs_1m") else ""))
    if "oversold_bounce" in setups:
        out.append("跌深超賣")
    if (k.get("rsi_14") or 0) >= 70:
        out.append("短線過熱")
    if k.get("days_to_earnings") is not None and k["days_to_earnings"] <= 21:
        out.append(f"{k['days_to_earnings']} 天後財報")
    return out


def eps_growth(o):
    """掃描器寫「次年 EPS 上修」，實際欄位是 next_year_eps_growth，也就是明年的預估成長率。"""
    match = re.search(r"次年 EPS 上修 \+(\d+)%", o["bucket_detail"].get("undervalued_catalyst", {}).get("evidence", ""))
    return int(match[1]) if match else None


def scan():
    from src.analysis.opportunity_scanner import prescreen
    result = prescreen(limit=60)
    board = result.get("strength") or {}
    themes = [t for t in board.get("themes") or [] if t.get("tier") != "discovery"]

    def theme(t):
        return {"name": t["theme"], "month": t["returns"].get("1m")}

    picks = [o for o in result["opportunities"]
             if o.get("direction") == "long" and not SKIP_SETUPS & set(o["setups"])]
    return {"scan": {
        "universe": result["universe_size"], "candidates": result["total_candidates"],
        "strong": [theme(t) for t in themes[:3]],
        "weak": [theme(t) for t in themes[-3:][::-1]] if len(themes) > 5 else [],
        "picks": [{"ticker": o["ticker"], "company": o.get("company"),
                   "price": o["key_numbers"].get("price"), "reasons": reasons(o), "eps_growth": eps_growth(o),
                   "discount": o["key_numbers"].get("valuation_diff_pct")}
                  for o in picks[:MAX_OPPORTUNITIES]]}}


def holdings():
    from backend.app.database import SessionLocal
    from backend.app.routers.finance_digest import load_recent_items
    from scripts.daily_analysis import fetch_quotes, fetch_risk_flags, load_portfolio
    from scripts.portfolio_risk import compute_portfolio_risk
    from scripts.war_room import fetch_earnings_events
    today = datetime.now(TZ).date()
    db = SessionLocal()
    try:
        payload = load_portfolio(db)
        flags = fetch_risk_flags(payload["portfolio_names"], db)
    finally:
        db.close()
    events, _ = fetch_earnings_events()
    risk = compute_portfolio_risk(payload, earnings_events=events, analysis_date=today)
    tickers = set(risk["positions"])
    day = sum(p["market_value"] * p["day_change_pct"] / (100 + p["day_change_pct"])
              for p in risk["positions"].values() if p["day_change_pct"] is not None)
    summaries = [p["summary"] for p in payload["portfolios"].values()]
    soon = [e for e in events if e["ticker"] in tickers
            and 0 <= (date.fromisoformat(e["date"]) - today).days <= EARNINGS_DAYS]
    session = max((str(q["as_of"])[:10] for q in fetch_quotes(["SPY"]).values() if q.get("as_of")), default="")
    return {"holdings": {
        "session": session, "total": risk["total_value_usd"], "day": day, "cash_pct": risk["cash_pct"],
        "pnl": sum(s.get("net_gain") or 0 for s in summaries),
        "base": sum(s.get("net_base") or 0 for s in summaries),
        "positions": sorted(risk["positions"].values(), key=lambda p: -(p["weight_pct"] or 0)),
        "themes": risk["theme_exposure"], "warnings": [w["text"] for w in risk["warnings"]],
        "flags": [f for group in flags.values() for f in group],
        "bellwether": risk["bellwether_earnings"],
        "earnings": sorted(soon, key=lambda e: e["date"]),
        "articles": [{"title": x["title"], "url": x["url"], "date": x["date"],
                      "tickers": sorted(tickers & set(x.get("tickers") or []))}
                     for x in load_recent_items(days=7) if tickers & set(x.get("tickers") or [])],
    }}


PARTS = {"news": news, "scan": scan, "holdings": holdings}


def main():
    parser = argparse.ArgumentParser(description="準備電子報資料")
    parser.add_argument("--only", nargs="+", choices=PARTS, default=list(PARTS))
    parser.add_argument("--force", action="store_true", help="今天做過的也重做")
    args = parser.parse_args()
    path = OUT / f"{datetime.now(TZ).date()}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    todo = [k for k in args.only if args.force or k not in data.get("done", [])]
    failed = False
    with ThreadPoolExecutor(3) as pool:
        jobs = {k: pool.submit(PARTS[k]) for k in todo}
        for key, job in jobs.items():
            try:
                data |= job.result()
                data["done"] = sorted({*data.get("done", []), key})
                print(f"✅ {key}")
            except Exception as exc:  # 一份失敗只少一段，不擋其他份
                failed = True
                print(f"{key} 失敗（{type(exc).__name__}：{exc}）", file=sys.stderr)
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
