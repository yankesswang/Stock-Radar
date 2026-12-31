#!/usr/bin/env python3
"""Stock Radar 電子報，每天兩封：
- Stock Radar：大盤、我的持倉、新聞、異動股、機會掃描、財報、投資文章、投資影片、Podcast
- Tech Talks：digital_KOL 其他頻道的影片筆記

一則一張卡片：導言、幾個重點、一個結論。完整內容在筆記裡，信裡不重抄。

資料來自本機 API，排成 HTML 後上傳 Google Drive，再由 Google Apps Script 寄出
（這台的網路擋寄信埠）。只用標準函式庫；新聞、掃描、持倉由 newsletter_data.py 先算好。
Stock Radar 那封有個人持股與損益，只能寄給自己。

用法：
    newsletter.py                  上傳今天的兩封；送過的、沒有新內容的會略過
    newsletter.py --preview DIR    只輸出 HTML 到資料夾，不上傳、不記錄

環境變數：STOCK_RADAR_API、DKOL_API、DKOL_DIR、NEWSLETTER_REMOTE、RCLONE
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from html import escape, unescape
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Taipei")
API = os.getenv("STOCK_RADAR_API", "http://127.0.0.1:6000/api")
DKOL_API = os.getenv("DKOL_API", "http://127.0.0.1:8766/api")
DKOL = Path(os.getenv("DKOL_DIR", Path.home() / "Project/digital_KOL"))
REMOTE = os.getenv("NEWSLETTER_REMOTE", "gdrive:stock_radar_newsletter")
STATE = Path.home() / ".local/state/stock-radar/newsletter.json"
DATA = Path(__file__).resolve().parents[1] / "data"
NOTE_DAYS = 4  # 只收近幾天發布的內容，補做的舊集數不進信
DAILY_CHANNELS = {"視野環球財經"}  # 即時盤勢，過了當天就沒用，只收當天那支
MAX_NOTES = 6  # 每一類最多幾篇，其餘留到隔天
MAX_KOL = 10  # digital_KOL 一天約 9 篇，依每日優先閱讀的分數排序
MAX_POINTS = 3  # 每則幾個重點
MAX_STOCKS = 6  # 個股看法最多幾檔
KOL_CARDS = 4  # digital_KOL 分數最高的幾篇做成卡片，其餘各列一句
MAX_ARTICLE_POINTS = 5  # 投資文章比影音詳細：機制、數字、投資含義都放
MAX_IMAGES = 2
MAX_BYTES = 98_000  # Gmail 超過約 102 KB 會截斷
MAX_MOVERS = 10
MAX_EARNINGS = 15
NOTES = ("videos", "podcasts", "kol")
# 每封信：標題、有哪些才算有新內容；只有財報日曆不寄，免得休市日天天重複
EDITIONS = {
    "market": ("Stock Radar", ("market", "articles", "videos", "podcasts")),
    "kol": ("Tech Talks", ("kol",)),
}

FONT = ("font-family:-apple-system,'PingFang TC','Microsoft JhengHei',"
        "'Noto Sans TC',sans-serif")
INK, BODY, MUTED, ACCENT, LINE = "#111827", "#374151", "#6b7280", "#1d4ed8", "#e5e7eb"
TEXT = f"font-size:16px;line-height:1.75;color:{BODY}"
P = "margin:0 0 12px"
CARD = "margin:0 0 20px;background:#fff;border-radius:12px;overflow:hidden"
PAD = "padding:22px 22px 14px"
LABEL = f"margin:26px 0 10px;font-size:13px;font-weight:700;letter-spacing:1px;color:{ACCENT}"
H2 = f"margin:36px 4px 12px;font-size:20px;line-height:1.4;color:{INK}"
H3 = f"margin:0 0 12px;font-size:22px;line-height:1.4;color:{INK}"
SMALL = f"margin:0 0 6px;font-size:13px;line-height:1.6;color:{MUTED}"
TD = f"padding:9px 4px;border-bottom:1px solid {LINE};vertical-align:top"


def api(path, base=API):
    with urlopen(f"{base}/{path}", timeout=60) as response:
        return json.load(response)


# ── 收資料 ──

def collect(today, state):
    """各段獨立抓：單一來源失敗只少一段，不擋整封信。"""
    paths = {
        "market": "market/overview", "macro": "macro/overview",
        "movers": "notifications/market-movers", "earnings": "earnings/calendar",
        "articles": f"finance-digest/recent?days={NOTE_DAYS}",
        "videos": "video-notes", "podcasts": "podcast-notes",
        "kol": "yt/digest/today",
    }

    def fetch(item):
        name, path = item
        try:
            if name == "kol":
                return name, api(path, DKOL_API)
            return name, api(path)
        except (URLError, OSError, ValueError) as exc:
            print(f"{name} 讀取失敗（{type(exc).__name__}）", file=sys.stderr)
            return name, None

    with ThreadPoolExecutor(4) as pool:
        raw = dict(pool.map(fetch, paths.items()))
    if all(value is None for value in raw.values()):
        raise RuntimeError("Stock Radar API 沒有回應")

    seen = set(state.get("notes", []))
    # 啟用當天只收前一天以後的，避免第一封塞滿舊筆記
    start = state.setdefault("since", str(today - timedelta(days=1)))
    since = max(start, str(today - timedelta(days=NOTE_DAYS)))

    def timely(item, items):
        """即時頻道：今天才整理好、而且是該頻道最新的一支。

        上傳日期可能標成前一天（時差），所以看整理完成的時間，不直接比日期。
        """
        if item.get("channel") not in DAILY_CHANNELS:
            return True
        def order(x):
            return x.get("date") or "", x.get("updated_at") or ""
        newest = max((x for x in items if x.get("channel") == item["channel"]), key=order)
        done = item.get("updated_at")
        return (item is newest and (item.get("date") or "") >= str(today - timedelta(days=1))
                and bool(done) and datetime.fromisoformat(done).astimezone(TZ).date() == today)

    def fresh(kind, id_key):
        everything = (raw[kind] or {}).get("items", [])
        items = [x for x in everything
                 if x.get("has_note") and (x.get("date") or "") >= since
                 and x.get(id_key) and x[id_key] not in seen and timely(x, everything)]
        return sorted(items, key=lambda x: x["date"], reverse=True)[:MAX_NOTES]

    # digital_KOL 的清單也含 Stock Radar 已有的頻道，扣掉以免同一支出現兩次
    known = {x.get("video_id") for x in (raw["videos"] or {}).get("items", [])}
    kol = [x for x in (raw["kol"] or {}).get("items", [])
           if (x.get("upload_date") or "") >= since and x["video_id"] not in seen | known
           and x.get("channel_name") not in DAILY_CHANNELS]
    kol = sorted(kol, key=lambda x: x.get("score") or 0, reverse=True)[:MAX_KOL]

    market = [x for x in (raw["market"] or {}).get("items", []) if x.get("ok")]
    session = max((x["last_date"] for x in market if x.get("asset_type") == "ETF"), default="")
    # 休市日沒有新的收盤資料，就不重複上一次的行情
    new_session = bool(session) and session != state.get("session")
    limit = str(today + timedelta(days=7))
    earnings = [e for e in (raw["earnings"] or {}).get("events", [])
                if str(today) <= e["date"] <= limit]
    videos = [load_note("video-notes", x, "video_id") for x in fresh("videos", "video_id")]
    others = [load_kol(x) for x in kol]
    with ThreadPoolExecutor(8) as pool:
        for note, url in zip(videos + others, pool.map(lambda x: thumbnail(x["id"]), videos + others)):
            note["thumbnail"] = url
        shown = videos + others[:KOL_CARDS]
        for note, url in zip(shown, pool.map(lambda x: avatar(x["id"]), shown)):
            note["avatar"] = url
        articles = [load_article(x) for x in fresh("articles", "url")]
        sites = {urljoin(x["url"], "/") for x in articles}
        logos = dict(zip(sites, pool.map(site_logo, sites)))
    for x in articles:
        x["artwork"] = logos[urljoin(x["url"], "/")]
    path = DATA / f"agent/newsletter/{today}.json"
    extra = read_json(path) if path.exists() else {}
    return {
        "news": extra.get("market_news") or [],
        "scan": extra.get("scan") or {} if new_session else {},
        "holdings": extra.get("holdings") or {} if new_session else {},
        "holding_news": extra.get("holding_news") or [],
        "session": session if new_session else "",
        "market": market if new_session else [],
        "macro": [x for x in (raw["macro"] or {}).get("items", []) if x.get("ok")]
        if new_session else [],
        "movers": (raw["movers"] or {}).get("events", []) if new_session else [],
        "earnings": sorted(earnings, key=lambda e: (e["date"], e["ticker"])),
        "articles": articles,
        "videos": videos,
        "podcasts": [load_note("podcast-notes", x, "episode_id")
                     for x in fresh("podcasts", "episode_id")],
        "kol": others,
    }


def site_logo(url):
    """文章來源的圖示：Substack 首頁的 og:image 就是正方形的刊物標誌；抓不到就不放。"""
    try:
        with urlopen(Request(urljoin(url, "/"), headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as reply:
            page = reply.read(500_000).decode("utf-8", "ignore")
    except (OSError, ValueError):
        return ""
    found = re.search(r'property="og:image" content="(https://substackcdn\.com/image/fetch/[^"]*w_400,h_400[^"]*)"', page)
    return unescape(found[1]) if found else ""


def thumbnail(video_id):
    """大尺寸縮圖不是每支都有，沒有就用一定存在的 320×180。"""
    url = f"https://i.ytimg.com/vi/{video_id}/"
    try:
        with urlopen(Request(url + "hq720.jpg", method="HEAD"), timeout=10):
            return url + "hq720.jpg"
    except OSError:
        return url + "mqdefault.jpg"


def avatar(video_id):
    """頻道頭像；合作影片的頁面沒有單一頻道，改看頻道頁。抓不到就不放。"""
    def fetch(path):
        with urlopen(Request(f"https://www.youtube.com/{path}", headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as reply:
            return reply.read(3_000_000).decode("utf-8", "ignore")

    try:
        page = fetch(f"watch?v={video_id}")
        found = re.search(r'"videoOwnerRenderer":\{"thumbnail":\{"thumbnails":\[\{"url":"(https://yt3\.[^"]+?)=s\d+', page)
        channel = re.search(r'"externalChannelId":"(UC[\w-]+)"', page)
        if not found and channel:
            found = re.search(r'property="og:image" content="(https://yt3\.[^"]+?)=s\d+', fetch(f"channel/{channel[1]}"))
    except (OSError, ValueError):
        return ""
    return f"https://yt3.ggpht.com/{found[1].split('/', 3)[3]}=s88-c-k-c0x00ffffff-no-rj" if found else ""


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def load_article(item):
    """API 的 TL;DR 只有 600 字，完整的在當天的日報檔。"""
    for full in read_json(DATA / f"finance-digest/{item['date']}.json").get("items") or []:
        if full.get("url") == item["url"]:
            return {**item, "tldr": full.get("tldr") or item.get("tldr"), "content": full.get("content") or ""}
    return item


def load_note(kind, item, id_key):
    note = read_json(DATA / kind / item[id_key] / "note.json")
    return {**item, **note, "id": item[id_key]}


def load_kol(item):
    note = read_json(DKOL / f"data/yt_studio/notes/{item['job_id']}/analysis.json")
    if not note:  # 筆記檔讀不到時，用清單裡的摘要
        note = {"tldr": {"核心主張": item.get("summary") or "", "核心重點": item.get("key_insights") or []}}
    title = short_title(item["title"])
    if not title.startswith(item["channel_name"]):
        title = f"{item['channel_name']}｜{title}"
    return {**note, "id": item["video_id"], "date": item["upload_date"], "title": title,
            "channel": item["channel_name"], "duration_sec": item.get("duration_sec"),
            "url": f"https://www.youtube.com/watch?v={item['video_id']}"}


# ── 排版 ──

def inline(text):
    text = escape(re.sub(r"[ \t\r\n]+", " ", str(text)).strip())
    text = re.sub(r"!\[\[[^\]]*\]\]|!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', text)
    text = re.sub(r"==(.+?)==", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)


def para(text):
    return f'<p style="{P}">{inline(text)}</p>'


def change(pct):
    if pct is None:
        return "—"
    color = "#15803d" if pct > 0 else "#b91c1c" if pct < 0 else "#555"
    return f'<span style="color:{color}">{pct:+.2f}%</span>'


def table(rows, header=None, align="right"):
    def cells(row, tag, style):
        return "".join(
            f'<{tag} style="{style}{";text-align:right" if i and align == "right" else ""}">{cell}</{tag}>'
            for i, cell in enumerate(row))
    head = f"<tr>{cells(header, 'th', f'{TD};font-size:13px;color:{MUTED};font-weight:normal;text-align:left')}</tr>" if header else ""
    body = "".join(f"<tr>{cells(row, 'td', TD)}</tr>" for row in rows)
    return ('<table width="100%" cellpadding="0" cellspacing="0" '
            f'style="border-collapse:collapse;margin:0 0 12px;font-size:15px;line-height:1.6;color:{BODY}">{head}{body}</table>')


TILES = ("SPY", "QQQ", "VIX", "^VIX")


def market_label(item):
    """ETF 報的是基金價格，不是指數點位，標出代號以免誤讀。"""
    return escape(item["label"]) + (f"（{escape(item['symbol'])}）" if item["symbol"].isalpha() else "")


def tiles(market):
    """最常看的三個數字放大。"""
    cells = "".join(
        f'<td width="33%" style="padding:0 4px 16px;text-align:center"><span style="font-size:13px;color:{MUTED}">'
        f'{market_label(x)}</span><br><b style="font-size:22px">{change(x["change_pct"])}</b><br>'
        f'<span style="font-size:13px;color:{MUTED}">{x["price"]:,.2f}</span></td>'
        for x in market if x["symbol"] in TILES)
    return f'<table width="100%" cellpadding="0" cellspacing="0">{"<tr>" + cells + "</tr>"}</table>' if cells else ""


def name_cell(ticker, name):
    label = f"<b>{escape(ticker)}</b>"
    return label if not name or name == ticker else f"{label} {escape(name)}"


def short_title(title):
    """筆記標題開頭帶日期與頻道，日期在信裡是多餘的。"""
    return re.sub(r"^\d{4}-\d{2}-\d{2}\s+", "", title)


def split_title(item):
    """「頻道｜標題」→ (頻道, 標題)。"""
    title = short_title(item["title"])
    source = item.get("source") or item.get("channel") or item.get("channel_name") or ""
    head, sep, rest = title.partition("｜")
    if sep and (not source or head in source or source in head):
        return head, rest
    return source, title.removeprefix("主題：")


def card(item, body, image="", logo="", logo_size=80):
    source, title = split_title(item)
    minutes = round((item.get("duration_sec") or 0) / 60)
    kicker = escape(source) + (f" · {minutes} 分鐘" if minutes else "")
    url = item.get("url") or ""
    link = f'<a href="{escape(url)}" style="color:{INK};text-decoration:none">' if url.startswith(
        ("http://", "https://")) else ""
    end = "</a>" if link else ""
    if image:
        image = (f'{link}<img src="{escape(image)}" alt="" width="600" '
                 f'style="display:block;width:100%;height:auto">{end}')
    kicker = f'<p style="{SMALL};color:{ACCENT};font-weight:700">{kicker}</p>' if kicker else ""
    if logo.startswith("https://"):
        kicker = (f'<table cellpadding="0" cellspacing="0" style="margin:0 0 10px"><tr><td style="padding:0 12px 0 0">'
                  f'<img src="{escape(logo)}" alt="" width="{logo_size}" height="{logo_size}" style="display:block;border:1px solid {LINE};border-radius:10px"></td>'
                  f'<td style="vertical-align:middle">{kicker.replace("0 0 6px", "0", 1)}</td></tr></table>')
    return (f'<div style="{CARD}">{image}<div style="{PAD}">{kicker}'
            + f'<h3 style="{H3}">{link}{escape(title)}{end}</h3>{body}</div></div>')


def label(text):
    return f'<p style="{LABEL}">{text}</p>'


def plain(text):
    """內文的粗體太密就等於沒有重點，只留標題粗體。"""
    return inline(re.sub(r"\*\*", "", str(text)))


def pill(stance):
    if not stance:
        return ""
    color, tint = (("#15803d", "#e8f5ec") if "多" in stance else
                   ("#b91c1c", "#fdecec") if "空" in stance else (MUTED, "#f1f2f4"))
    return (f'<span style="display:inline-block;padding:0 8px;border-radius:9px;font-size:12px;'
            f'background:{tint};color:{color}">{escape(stance)}</span>')


def stock_table(calls):
    # 看法自成一欄，才不會隨代號長短左右跑
    rows = [[f'<b style="color:{INK}">{escape(x.get("標的") or "—")}</b>', pill(x.get("看法")),
             plain(x.get("理由") or x.get("做法") or "")] for x in calls[:MAX_STOCKS]]
    return label("個股看法") + table(rows, align="left") if rows else ""


def tldr_parts(text):
    """投資文章的 TL;DR（「- **分類**：…」加子條列）→ {分類: [每一點]}。"""
    parts = {}
    for part in re.split(r"^(?=- \*\*)", text, flags=re.M):
        head = re.match(r"- \*\*(.+?)\*\*[：:][ \t]*(.*)", part)
        if head:
            children = re.findall(r"^\s+(?:[-*]|\d+[.)])\s+(.+)$", part[head.end():], re.M)
            parts[head[1]] = ([head[2]] if head[2] else []) + children
    return parts


def key_images(content):
    """有數據的圖才放：圖說裡要有數字，K 線圖和沒有圖說的不要。"""
    found = re.findall(r"!\[([^\]]+)\]\((https://[^)\s]+)\)", content)
    found = [(alt, url) for alt, url in found if len(re.findall(r"\d+", alt)) >= 2 and not re.search(r"K ?線|截圖", alt)]
    return "".join(
        f'<p style="margin:0 0 18px"><img src="{escape(url)}" alt="{escape(alt)}" width="556" '
        f'style="display:block;width:100%;height:auto;border-radius:8px">'
        f'<span style="font-size:13px;line-height:1.6;color:{MUTED}">{escape(alt)}</span></p>' for alt, url in found[:MAX_IMAGES])


def implications(content):
    """筆記各章的「投資含義」提示框。"""
    return [" ".join(re.findall(r"^>\s*(.+)$", block, re.M)) for block in
            re.findall(r"^> 💡 \*\*投資含義\*\*\s*\n((?:>.*\n?)+)", content, re.M)]


def chapters(content):
    """「## 一、結論式標題」加該章第一點；標題已經有在別處呈現的章節跳過。"""
    points = []
    for part in re.split(r"^## ", content, flags=re.M)[1:]:
        title, _, body = part.partition("\n")
        title = re.sub(r"^(?:[一二三四五六七八九十]+、|\d+[.、]\s*)", "", title.strip())
        # 先提問、後面才回答的那點不適合單獨拿出來
        first = next((x for x in re.findall(r"^- (.+)$", body, re.M)
                      if "問題" not in x[:14] and not x.endswith("？")), "")
        if first and not re.search(r"TL;DR|操作|風險|數字|數據|速查|速覽|洞見|結論|個股|標的|原文", title):
            points.append(f"**{title}**：{re.sub(r'^[*][*].+?[*][*][：:]?', '', first).strip() or first}")
    return points


def claims(text):
    return bullets(f'<b style="color:{INK}">{plain(x)}</b>' for x in split_points(text))


def split_single(lines):
    """有些筆記把所有內容寫成一行，拆開才好讀。"""
    return (split_points(lines[0]) if len(lines) == 1 else lines)[:MAX_ARTICLE_POINTS]


def article(item):
    parts = tldr_parts(item.get("tldr") or "")
    if not parts:
        return card(item, claims(item.get("tldr") or ""), logo=item.get("artwork") or "")
    advice = [x for x in parts.get("操作建議", []) if "沒有給操作建議" not in x]
    points = parts.get("關鍵機制", [])
    if len(points) < 2:  # 只有一條因果鏈的，再補各章重點
        points = points + chapters(item.get("content") or "")
    figures = parts.get("重要數字", [])
    figures = split_single(figures)
    meaning = [split_points(x)[0] for x in implications(item.get("content") or "") if x][:MAX_POINTS]
    risk = next((v for k, v in parts.items() if k.startswith("風險")), [])
    held = "、".join(item.get("held") or [])
    return card(item, (f'<p style="{SMALL}">提到你的持股：{escape(held)}</p>' if held else "")
                + claims("".join(parts.get("核心主張", [])))
                + label("為什麼") + bullets(map(topic, points[:MAX_ARTICLE_POINTS]))
                + key_images(item.get("content") or "")
                + "".join(label(name) + bullets(plain(x) for x in lines) for name, lines in (
                    ("重要數字", figures), ("對投資的意義", meaning),
                    ("作者的操作建議", split_single(advice)), ("風險", split_single(risk))) if lines),
                logo=item.get("artwork") or "")


def media(note):
    tldr = note.get("tldr") or {}
    points = (tldr.get("核心重點") or [])[:MAX_POINTS]
    body = (claims(tldr.get("核心主張") or note.get("summary") or "")
            + (label("重點") + bullets(map(topic, points)) if points else "") + stock_table(note.get("calls") or []))
    body += next((label(k) + bullets(plain(x) for x in split_points(str(tldr[k]))[:MAX_POINTS])
                  for k in ("操作建議", "重要結論") if tldr.get(k)), "")
    # 只提醒信裡真的有出現的數字
    missing = {str(x.get("數字")) for x in (note.get("number_check") or {}).get("missing") or []}
    shown = sorted(x for x in missing if re.search(rf"(?<![\d.]){re.escape(x)}(?![\d.])", re.sub("<[^>]+>", " ", body)))
    if shown:
        body += f'<p style="{SMALL}">逐字稿裡找不到、請自行核對的數字：{escape("、".join(shown))}</p>'
    if note.get("thumbnail"):
        return card(note, body, note["thumbnail"], note.get("avatar") or "", 40)
    return card(note, body, logo=note.get("artwork") or "")  # Podcast 沒有縮圖，放節目封面


def one_liners(notes):
    """排在後面的影片：標題加一句主張。"""
    lines = []
    for note in notes:
        source, title = split_title(note)
        tldr = note.get("tldr") or {}
        if isinstance(tldr, str):  # 文章的 tldr 是 Markdown
            tldr = {k: "".join(v) for k, v in tldr_parts(tldr).items()}
        claim = split_points(tldr.get("核心主張") or note.get("summary") or "")
        lines.append(f'<a href="{escape(note["url"])}" style="color:{INK};font-weight:700">{escape(title)}</a>'
                     f'　<span style="font-size:13px;color:{MUTED}">{escape(source)}</span>' + sub_bullets(claim[:2]))
    return f'<div style="{CARD}"><div style="{PAD}">{label("也值得一看").replace("26px", "0", 1)}{bullets(lines)}</div></div>'


def news_list(items):
    """標題就是連結；有讀過內文的才有摘要。"""
    return bullets(
        (f'<b>{escape(x["ticker"])}</b>　' if x["ticker"].isascii() else "")
        + f'<a href="{escape(x["url"])}" title="{escape(x["original"])}" style="color:{INK}{";font-weight:700" if x.get("points") else ""}">{escape(x["title"])}</a>'
        + sub_bullets(x.get("points") or [])
        for x in items)


def sub_bullets(points):
    return "".join(f'<div style="padding:3px 0 0 14px;text-indent:-14px;font-size:15px;line-height:1.65">– {plain(x)}</div>'
                   for x in points)


def split_points(text):
    """一段話拆成一句一點；括號和引號裡的標點不拆，太短的併回前一點。"""
    parts, depth, start = [], 0, 0
    for i, char in enumerate(text):
        depth += (char in "（「『(") - (char in "）」』)")
        dash = text[i:i + 2] == "——" and min(i - start, len(text) - i) > 12  # 長句用破折號接的也拆開
        if (char in "。；" or dash) and depth <= 0:
            parts.append(text[start:i])
            start = i + (2 if dash else 1)
    out = []
    for part in filter(None, (x.strip() for x in [*parts, text[start:]])):
        if out and len(part) < 4:
            out[-1] += "；" + part
        else:
            out.append(part)
    return out


def topic(item):
    """「**小標**：說明」→ 粗體小標，說明逐句列在下面。"""
    match = re.match(r"\*\*(.+?)\*\*[：:，,、—\s]*(.*)", item, re.S)
    if not match or not match[2]:
        return plain(item)
    return f'<b style="color:{INK}">{plain(match[1])}</b>' + sub_bullets(split_points(match[2])[:3])


def bullets(lines):
    """用表格排，Gmail 和 Outlook 的縮排才一致。"""
    return ('<table width="100%" cellpadding="0" cellspacing="0" style="' + TEXT + '">' + "".join(
        f'<tr><td width="18" style="padding:0 0 10px;vertical-align:top;color:{ACCENT}">•</td>'
        f'<td style="padding:0 0 10px;vertical-align:top">{line}</td></tr>' for line in lines) + "</table>")


def scan_section(scan):
    def themes(items):
        return "、".join(f'{escape(t["name"])} {change(t["month"])}' for t in items if t["month"] is not None)
    body = "".join(f'<p style="{P}"><b style="color:{INK}">近一月{word}</b>　{themes(items)}</p>'
                   for word, items in (("強勢", scan["strong"]), ("弱勢", scan["weak"])) if items)
    rows = []
    for x in scan["picks"]:
        name = x["company"] if x["company"] != x["ticker"] else ""
        why = f'<br><span style="font-size:13px;color:{MUTED}">{escape("、".join(x["reasons"]))}</span>' if x["reasons"] else ""
        rows.append([name_cell(x["ticker"], name) + why, f"{x['price']:,.2f}" if x.get("price") else "—",
                     f"{x['discount']:.0f}%" if (x.get("discount") or 0) > 0 else "—",
                     f"+{x['eps_growth']}%" if x.get("eps_growth") else "—"])
    if rows:
        body += (table(rows, ["", "股價", "低估幅度", "明年獲利預估"])
                 + f'<p style="{SMALL}">量化初篩，還沒查證基本面。低估幅度是系統估的合理價和現價的差距。</p>')
    return body


def attention(flags):
    """跌破、突破、超買超賣優先；只是「接近」的留最近的幾個。"""
    def distance(text):
        match = re.search(r"距 ([\d.]+)%", text)
        return float(match[1]) if match else 0
    texts = [re.sub(r"^[↑↓]\s*|[，,]?\s*強度 ★+|，可留意反彈機會", "", f["message"]) for f in flags if f["level"] != "info"]
    near = sorted((x for x in texts if "接近" in x), key=distance)
    return [x for x in texts if "接近" not in x] + [x for x in near if distance(x) <= 1]


def holdings_section(h):
    """只列事實，不下買賣指令。"""
    def money(value):
        return f"{'-' if value < 0 else '+'}${abs(value):,.0f}"
    before = h["total"] - h["day"]
    cells = [("總值", f"${h['total']:,.0f}", f"現金 {h['cash_pct']:.0f}%"),
             ("當日", change(h["day"] / before * 100 if before else None), money(h["day"])),
             ("累計", change(h["pnl"] / h["base"] * 100 if h["base"] else None), money(h["pnl"]))]
    summary = ('<table width="100%" cellpadding="0" cellspacing="0"><tr>' + "".join(
        f'<td width="33%" style="padding:0 4px 16px;text-align:center"><span style="font-size:13px;color:{MUTED}">{a}</span>'
        f'<br><b style="font-size:22px">{b}</b><br><span style="font-size:13px;color:{MUTED}">{c}</span></td>'
        for a, b, c in cells) + "</tr></table>")
    rows = [[f'<b>{escape(p["ticker"])}</b> <span style="font-size:13px;color:{MUTED}">{p["weight_pct"]:.1f}%</span>',
             f"{p['current_price']:,.2f}", change(p["day_change_pct"]), change(p["return_pct"])] for p in h["positions"]]
    points = h["warnings"] + attention(h["flags"])
    points += [f"{t['name']}佔 {t['weight_pct']:.1f}%：{'、'.join(t['tickers'])}" for t in h["themes"] if t["count"] > 1]
    return (summary + table(rows, ["持股與權重", "股價", "當日", "累計"])
            + (label("要留意") + bullets(map(plain, points)) if points else ""))


WHEN = {"BMO": "盤前", "AMC": "盤後"}


def holding_earnings(h):
    dates = [[e["date"], name_cell(e["ticker"], ""), WHEN.get(e.get("time_of_day"), ""), bool(e.get("date_confirmed"))]
             for e in h["earnings"]]
    dates += [[b["date"], name_cell(b["ticker"], "") + f'<br><span style="font-size:13px;color:{MUTED}">沒持有，'
               f'但會牽動 {escape("、".join(b["theme_tickers"]))}</span>', "", True] for b in h["bellwether"] if not b["held"]]
    rows = [[name, day[5:].replace("-", "/") + ("" if sure else "（暫定）"), slot] for day, name, slot, sure in sorted(dates)]
    return label("我的持股") + table(rows) if rows else ""


def select(edition, data):
    """只留這封信要放的段落，其餘清空。"""
    return {k: v if (k == "kol") == (edition == "kol") else type(v)() for k, v in data.items()}


def subject(edition, data, today):
    name = EDITIONS[edition][0]
    spx = next((x for x in data["market"] if x["symbol"] == "SPY"), None)
    if spx:
        return f"{name} {today}｜S&P 500 {spx['change_pct']:+.2f}%"
    lead = next((x["title"] for k in ("articles", *NOTES) for x in data[k]), "")
    return f"{name} {today}" + (f"｜{short_title(lead)}" if lead else "")


def render(edition, data, today):
    """信太大時，讓各類排在後面的筆記從卡片縮成一句話；文章最後才縮。"""
    for cards, articles in ((MAX_NOTES, MAX_NOTES), (3, MAX_NOTES), (2, MAX_NOTES), (1, MAX_NOTES), (1, 2), (1, 1), (0, 1)):
        html = page(edition, data, today, cards, articles)
        if len(html.encode()) <= MAX_BYTES:
            break
    return html


def page(edition, data, today, max_cards, max_articles):
    parts = []

    def section(title, body, boxed=True):
        if boxed:
            body = f'<div style="{CARD}"><div style="{PAD}">{body}</div></div>'
        heading = f'<h2 style="{H2}">{title}</h2>' if title else ""
        parts.append(heading + body)

    if data["market"]:
        rows = [[market_label(x), f"{x['price']:,.2f}", change(x["change_pct"])] for x in data["market"] if x["symbol"] not in TILES]
        for x in data["macro"]:
            if x["symbol"] in ("^TNX", "CL=F") or x["label"] in ("10Y Treasury", "Crude Oil"):
                value = f"{x['price']:.2f}%" if x["unit"] == "%" else f"{x['price']:,.2f}"
                # 殖利率的漲跌幅容易和百分點混淆，只列水準
                rows.append([escape(x["label"]), value,
                             "" if x["unit"] == "%" else change(x["change_pct"])])
        section(f"大盤（美東 {data['session'][5:].replace('-', '/')} 收盤）", tiles(data["market"]) + table(rows))
    holdings = data["holdings"]
    if holdings:
        section("我的持倉", holdings_section(holdings))
    if data["news"] or data["holding_news"]:
        own = data["holding_news"]
        section("新聞", (label("市場").replace("26px", "0", 1) + news_list(data["news"]) if data["news"] else "")
                + (label("我的持股") + news_list(own) if own else ""))
    if data["movers"]:
        rows = [[name_cell(x["ticker"], x.get("company_name")), f"{x['price']:,.2f}",
                 change(x["change_pct"]), f"{x['volume_ratio']:.1f} 倍" if x.get("volume_ratio") else "—"]
                for x in data["movers"][:MAX_MOVERS]]
        section("異動股", table(rows, ["", "股價", "漲跌", "量／20 日均量"]))
    if data["scan"]:
        section("機會掃描", scan_section(data["scan"]))
    if data["earnings"] or holdings:
        rows = [[name_cell(e["ticker"], e.get("company_name")),
                 e["date"][5:].replace("-", "/") + ("" if e.get("date_confirmed") else "（暫定）"),
                 WHEN.get(e.get("time_of_day"), ""),
                 f"{e['eps_estimate']:.2f}" if e.get("eps_estimate") is not None else "—"]
                for e in data["earnings"][:MAX_EARNINGS]]
        more = len(data["earnings"]) - MAX_EARNINGS
        body = (label("未來 7 天").replace("26px", "0", 1) + table(rows, ["", "日期", "時段", "預估 EPS"])
                + (para(f"另有 {more} 家") if more > 0 else "")) if rows else ""
        body += holding_earnings(holdings) if holdings else ""
        if body:
            section("財報", body)
    if holdings:
        held = {x["url"]: x["tickers"] for x in holdings["articles"]}
        data = {**data, "articles": [{**x, "held": held.get(x["url"])} for x in data["articles"]]}
    groups = {"articles": ("投資文章", article), "videos": ("投資影片", media),
              "podcasts": ("Podcast", media), "kol": ("", media)}  # 信的標題就是 Tech Talks
    for key, (title, render_note) in groups.items():
        notes = data[key]
        cards = notes[:max_articles if key == "articles" else min(max_cards, KOL_CARDS) if key == "kol" else max_cards]
        rest = notes[len(cards):]
        if notes:
            section(title, "".join(map(render_note, cards)) + (one_liners(rest) if rest else ""), boxed=False)
    weekday = "一二三四五六日"[today.weekday()]
    return (
        '<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        f"<title>{escape(subject(edition, data, today))}</title></head>"
        f'<body style="margin:0;background:#eef0f4;{FONT}">'
        f'<div style="max-width:600px;margin:0 auto;padding:16px 10px 32px;{TEXT}">'
        f'<div style="margin:0 0 20px;padding:26px 22px;background:{INK};border-radius:12px;color:#fff">'
        f'<h1 style="margin:0;font-size:28px;line-height:1.3;color:#fff">{EDITIONS[edition][0]}</h1>'
        f'<p style="margin:4px 0 0;font-size:14px;color:#cbd5e1">{today.year} 年 {today.month} 月 {today.day} 日　週{weekday}</p></div>'
        + "".join(parts) + "</div></body></html>")


# ── 送出 ──

def upload(html, name):
    rclone = os.getenv("RCLONE") or shutil.which("rclone") or Path.home() / ".local/bin/rclone"
    for attempt in range(3):  # rclone 共用額度偶爾用滿，隔一下就好
        try:
            subprocess.run([rclone, "rcat", f"{REMOTE.rstrip('/')}/{name}"],
                           input=html.encode(), check=True, timeout=120)
            return
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(20)


def load_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def main():
    parser = argparse.ArgumentParser(description="產生並送出 Stock Radar 電子報")
    parser.add_argument("--preview", type=Path, metavar="DIR")
    args = parser.parse_args()
    today = datetime.now(TZ).date()
    state = {} if args.preview else load_state()  # 預覽要看得到今天已寄過的內容
    sent = state.setdefault("sent", {})
    todo = [x for x in EDITIONS if sent.get(x) != str(today)]
    if not todo:
        print("今天已送出")
        return 0
    everything = collect(today, state)
    failed = False
    for edition in todo:
        name, triggers = EDITIONS[edition]
        data = select(edition, everything)
        if not any(data[k] for k in triggers):
            print(f"{name}：沒有新內容，不寄")
            continue
        html = render(edition, data, today)
        if args.preview:
            args.preview.mkdir(parents=True, exist_ok=True)
            (args.preview / f"{today}-{edition}.html").write_text(html, encoding="utf-8")
            continue
        try:
            upload(html, f"{today}-{edition}.html")
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"{name}：上傳失敗（{type(exc).__name__}）", file=sys.stderr)
            failed = True  # 另一封照送，這封下次重試
            continue
        sent[edition] = str(today)
        if data["market"]:
            state["session"] = data["session"]
        seen = [x["url"] for x in data["articles"]] + [x["id"] for k in NOTES for x in data[k]]
        state["notes"] = (state.get("notes", []) + seen)[-500:]
        save_state(state)
        print(f"✅ {name}：已送出")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
