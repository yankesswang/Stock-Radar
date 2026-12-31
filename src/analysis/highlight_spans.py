"""自動畫重點的共用模組：挑選標準、提示詞、處數與逐字核對都在這裡。

同一個檔案放在三個專案，內容必須一模一樣（各專案的測試會比對）：
  paper_atlas/pipelines/notes、digital_KOL/dkol/yt_studio、Stock-Radar/src/analysis
只用標準函式庫。各專案自己決定哪些句子可以標、標記存到哪裡。

標準來自使用者認可的版本（2026-12-31）：少而完整，每處單獨看就懂。
"""
import re

VERSION = 2                     # 改挑選標準就加一；看得出一篇的重點是用哪一版畫的
COLORS = ("yellow", "green", "pink")
MOST = 15                       # 一篇最多幾處
PER_GROUP = 2                   # 一個小節最多幾處
SHORT, LONG = 9, 46             # 一處的長度，見 weight()
RULES = """讀者只會掃過畫線的地方，所以每一處都要單獨看就懂，全部連起來就是這篇的重點。

怎麼挑：
- 先讀完全部，再挑讀者最該帶走的說法。分散到不同小節，通常一節一處，最多兩處；沒有重點的小節就跳過。
- 優先挑有對比的句子（A 有多少，B 只有多少；重點是 A 而不是 B），以及因果、關鍵做法、出乎意料的結果、會讓結論失效的條件。
- 不挑：背景、過場、名詞解釋、設定細節、只是重複小節標題的話、和另一處意思相同的話。

每一處怎麼截：
- 截一個完整的子句，約 15–40 字。要看得出在講誰、怎麼了；結果要連同對象和比較基準一起截。
- 缺主詞、要看前一句才懂的，換一句。
- 不要整句或整段都畫，也不要只截數字或半句話。後面的補充說明（「說明……」「差距達……」「因此……」）不截。
- 括號裡的說明照抄，不要省略。
- 好：「僅用 10% 訓練資料，新方法成功率 95.69%，舊方法只有 62.50%」「遷移的代價不在傳輸本身，而在什麼時候傳」
- 不好：「都低於零」「62.50%」「提升效率」「因此這個方法」

顏色：yellow 是觀念、做法、建議；green 是有數字或明確比較的結果；pink 是問題、限制、風險。

逐字複製編號後面的連續文字，一個字都不能改，不含句末標點和「短詞：」開頭。"""


def weight(text: str) -> int:
    """閱讀長度：中文一字算 1，英數約 2.2 個字元算 1。"""
    wide = len(re.findall(r"[\u3000-\u9fff\uff00-\uffef]", text))
    return round(wide + len(re.findall(r"[!-~]", text)) / 2.2)


def plain(text: str) -> str:
    return text.replace("**", "")


def budget(rows) -> int:
    """這篇最多標幾處。長篇約 13–15，短文跟著變少。"""
    return min(MOST, 6 + sum(weight(plain(s)) for _, s in rows) // 1200, max(2, len(rows) // 4))


def schema(rows, limit: int) -> dict:
    return {"type": "object", "required": ["marks"], "additionalProperties": False, "properties": {
        "marks": {"type": "array", "maxItems": limit, "items": {
            "type": "object", "required": ["id", "quote", "color"], "additionalProperties": False,
            "properties": {"id": {"type": "integer", "minimum": 1, "maximum": len(rows)},
                           "quote": {"type": "string"}, "color": {"type": "string", "enum": list(COLORS)}}}}}}


def choose(rows, title: str, ask) -> list[tuple[int, str, str]]:
    """rows：[(小節, 原句)]，照閱讀順序。ask(prompt, schema) 回傳模型的 JSON 物件。
    回傳 [(第幾句, 要標的原文, 顏色)]，照閱讀順序；原文保留成對的 ** 粗體。"""
    if not rows:
        return []
    limit = budget(rows)
    wanted = limit + max(1, limit // 3)      # 多要幾處，補上核對時被擋掉的
    listing, previous = [], None
    for i, (group, sentence) in enumerate(rows, 1):
        if group != previous:
            listing.append(f"\n【{group}】")
            previous = group
        listing.append(f"{i}. {plain(sentence)}")
    answer = ask(f"""替筆記《{title}》畫重點，挑 {wanted} 處，最重要的排前面。

{RULES}

只輸出 JSON，例如 {{"marks":[{{"id":17,"quote":"遷移的代價不在傳輸本身，而在什麼時候傳","color":"yellow"}}]}}。

筆記：
{chr(10).join(listing)}""", schema(rows, wanted))
    _shorten(rows, answer, title, ask)
    return select(rows, answer, limit)


def _shorten(rows, answer, title: str, ask) -> None:
    """選對了但太長的句子，請模型自己縮短一次；由程式從逗號截斷會留下半句話。"""
    marks = answer.get("marks") if isinstance(answer, dict) else None
    long = {}
    for mark in marks if isinstance(marks, list) else []:
        i, quote = (mark.get("id"), mark.get("quote")) if isinstance(mark, dict) else (None, None)
        if type(i) is int and 1 <= i <= len(rows) and isinstance(quote, str) and i not in long:
            if weight(_NOTE.sub("", quote)) > LONG and _find(plain(rows[i - 1][1]), quote.strip("，。；、！？：,;!? ")):
                long[i] = mark
    if not long:
        return
    listing = "\n".join(f"{i}. {mark['quote']}" for i, mark in long.items())
    try:
        reply = ask(f"""下面是筆記《{title}》裡畫線的句子，都太長了。每一句只留最重要、單獨看就懂的一段連續原文，{LONG - 6} 字以內。
要有主詞、講完一件事，不能停在半句話。逐字複製，不能改字、不能拼接。沿用編號，顏色照填 yellow。

只輸出 JSON，例如 {{"marks":[{{"id":17,"quote":"遷移的代價不在傳輸本身，而在什麼時候傳","color":"yellow"}}]}}。

{listing}""", schema(rows, len(long)))
        for item in reply["marks"]:
            mark = long.get(item["id"])
            if mark and isinstance(item["quote"], str) and SHORT <= weight(item["quote"]) < weight(mark["quote"]):
                mark["quote"] = item["quote"]
    except Exception:  # noqa: BLE001 縮短是加分項，失敗就用原本的結果
        pass


_VAGUE = re.compile(r"^(?:這|那|此|它|其(?!他|餘|中)|該|因此|所以|然而|但|而|且|並(?!非|不)|也|卻|則|如果有的|重點是要)|那波|這件事|這種情況|那個時候")
_NOTE = re.compile(r"\s*（[^（）]*）|\s*\([^()]*\)")
_STOPS = "，。；：！？,;!?—"


def _fits(quote: str) -> bool:
    """括號裡的補充說明不算進長度，但整段仍不能太長。"""
    return SHORT <= weight(_NOTE.sub("", quote)) <= LONG and weight(quote) <= LONG * 1.4 and not _VAGUE.search(quote)


def _find(text: str, quote: str) -> tuple[int, int] | None:
    """quote 在 text 的位置，要剛好出現一次。模型抄寫時常省略括號說明，所以也比對去掉括號的版本。"""
    if text.count(quote) == 1:
        return text.index(quote), text.index(quote) + len(quote)
    kept = [i for i in range(len(text)) if not text[i].isspace()]
    for hidden in ([], [m.span() for m in _NOTE.finditer(text)]):
        at = [i for i in kept if not any(x <= i < y for x, y in hidden)]
        short = "".join(text[i] for i in at)
        for want in {re.sub(r"\s", "", quote), re.sub(r"\s", "", _NOTE.sub("", quote))}:
            if want and short.count(want) == 1:
                k = short.index(want)
                return at[k], at[k + len(want) - 1] + 1
    return None


def _clean(text: str, start: int, end: int) -> tuple[int, int] | None:
    """對齊到子句邊界：從中間截起的補到標點，太長的只在分號、破折號處截斷。"""
    a, b = start, end
    while a and not _stop(text, a - 1):
        a -= 1
    while b < len(text) and not _stop(text, b):
        b += 1
    inside = [i for i in range(start, end) if text[i] in "；;—" and _stop(text, i)]
    # 先求完整，再求不超長；同樣放得下時留住開頭的主詞
    spans = [(a, b), (a, end), (start, b), (start, end)]
    spans += [(x, i) for i in reversed(inside) for x in (a, start)]
    spans += [(i + 1, y) for i in inside for y in (b, end)]
    for x, y in spans:
        while x < y and (text[x].isspace() or text[x] in _STOPS):
            x += 1
        while y > x and (text[y - 1].isspace() or text[y - 1] in _STOPS):
            y -= 1
        if x < y and _fits(text[x:y]) and _balanced(text[x:y]) and not _cuts(text, x, y):
            return _tight(text, x, y)
    return None


_LEAD = re.compile(r"(?:但|而)?(?:論文|作者|研究|實驗)?(?:實際上|實際測到|實際|發現|結果顯示|指出)(?:，|的是，)?\s*(?=[^，]{6})")
_TAIL = re.compile(r"[，；—]+\s*(?:差距|相差|差 ?\d|兩者相差|說明|代表|顯示|表示|意味|因此|提升 ?\d|遠不|是唯一|是所有|且?沒有任何)[^，；—]*$")


def _tight(text: str, x: int, y: int) -> tuple[int, int]:
    """去掉「論文發現」這類開場，以及「差距達…」「說明…」這類補述；剩下的仍要夠完整。"""
    for pattern in (_TAIL, _LEAD):
        found = pattern.search(text[x:y]) if pattern is _TAIL else pattern.match(text[x:y])
        if not found:
            continue
        a, b = (x, x + found.start()) if pattern is _TAIL else (x + found.end(), y)
        if weight(text[a:b]) >= 14 and _balanced(text[a:b]) and not _cuts(text, a, b) and not _VAGUE.search(text[a:b]):
            x, y = a, b
    return x, y


def _stop(text: str, i: int) -> bool:
    """這個字是不是子句邊界。括號裡的逗號、1,042 的逗號不算。"""
    if text[i] not in _STOPS or text[i] == "," and text[i - 1:i].isdigit() and text[i + 1:i + 2].isdigit():
        return False
    before = text[:i]
    return all(before.count(x) <= before.count(y) for x, y in ("（）", "()", "「」", "『』"))


def _balanced(quote: str) -> bool:
    return all(quote.count(x) == quote.count(y) for x, y in ("()", "（）", "「」", "『』"))


def _cuts(text: str, start: int, end: int) -> bool:
    """切斷英數字、數字單位或否定詞，意思會變。"""
    for k in (start, end):
        if 0 < k < len(text) and re.match(r"[A-Za-z0-9]", text[k - 1]) and re.match(r"[A-Za-z0-9]", text[k]):
            return True
    return bool(start and text[start - 1] in "不未無非沒"
                or text[end - 1].isdigit() and re.match(r"\s?[%％]|[.,]\d|\s?[倍萬億兆]|\s?個百分點", text[end:])
                or text[start].isdigit() and re.search(r"\d[.,]$|[-−+$~<>≈]$", text[:start]))


def _with_bold(raw: str, start: int, end: int) -> str | None:
    """純文字位置換回原文；不跨過半個 ** 粗體。"""
    at = [j for j, ch in enumerate(raw) if ch != "*"]
    a, b = at[start], at[end - 1] + 1
    if raw[:a].endswith("**") and raw[:a].count("**") % 2:
        a -= 2
    if raw[b:].startswith("**") and raw[:b].count("**") % 2:
        b += 2
    return None if raw[a:b].count("**") % 2 or raw[:a].count("**") % 2 else raw[a:b]


def _check(raw: str, quote: str) -> tuple[str, str] | None:
    """(原文片段, 純文字)；對不上原文或單獨看不懂就回 None。"""
    text = plain(raw)
    found = _find(text, quote.strip().strip("，。；、！？：,;!?").strip())
    if not found:
        return None
    start, end = found
    if lead := re.match(r"\*\*[^*]+\*\*\s*[：:]\s*|\*\*[^*]+[：:]\*\*\s*", raw):   # 開頭的「**短詞**：」不標
        start = max(start, len(plain(lead[0])))
    span = _clean(text, start, end) if start < end else None
    if not span or len(re.findall(r"[\u4e00-\u9fff]", text[slice(*span)])) < 4:
        return None
    marked = _with_bold(raw, *span)
    return (marked, text[slice(*span)]) if marked else None


def _repeats(quote: str, seen: list[str]) -> bool:
    """同一件事講兩次：文字互相包含，或引用同一組數字。"""
    key = re.sub(r"\W", "", quote).lower()
    numbers = set(re.findall(r"\d+(?:\.\d+)?", quote))
    for other in seen:
        old = re.sub(r"\W", "", other).lower()
        if key in old or old in key or len(numbers & set(re.findall(r"\d+(?:\.\d+)?", other))) >= 2:
            return True
    return False


def select(rows, answer: dict, limit: int) -> list[tuple[int, str, str]]:
    marks = answer.get("marks") if isinstance(answer, dict) else None
    if not isinstance(marks, list):
        raise ValueError("重點格式錯誤")
    found, used, seen = {}, {}, []
    for item in marks:
        if len(found) >= limit:
            break
        if not isinstance(item, dict):
            continue
        i, quote, color = (item.get(k) for k in ("id", "quote", "color"))
        if not isinstance(quote, str) or color not in COLORS:
            continue
        near = [i - 1] if type(i) is int and 1 <= i <= len(rows) else []
        others = [j for j, (_, s) in enumerate(rows) if _find(plain(s), quote.strip("，。；、！？：,;!? "))]
        if not (near and near[0] in others):        # 編號寫錯但原文只出現在一句裡
            near = others if len(others) == 1 else []
        if not near or near[0] in found:
            continue
        at = near[0]
        checked = _check(rows[at][1], quote)
        group = rows[at][0]
        if not checked or used.get(group, 0) >= PER_GROUP or _repeats(checked[1], seen):
            continue
        if color == "green" and not re.search(r"\d|一半|[一二三四五六七八九十兩][成倍萬億]|優於|低於|高於|落後|超越|勝過", checked[1]):
            color = "yellow"
        found[at] = (checked[0], color)
        used[group] = used.get(group, 0) + 1
        seen.append(checked[1])
    if marks and not found:
        raise ValueError("模型沒有選出可核對的重點")
    return [(at, *found[at]) for at in sorted(found)]


# ── Markdown 筆記：哪些句子可以標 ──

_BULLET = re.compile(r"^\s*(?:>\s*)*(?:(?:[-+*]|\d+[.)])\s+)?")
_SENTENCE = re.compile(r"[^。！？!?]+(?:[。！？!?]+[」』”）)]*|$)")
_MARKUP = re.compile(r"[`<>\[\]|~\\_=]|https?:")             # 公式、連結、程式碼不拆開來標
_GUIDE = re.compile(r"\*\*(?:怎麼看|一句話讀表|關鍵數字)")
_SKIP_SECTION = re.compile(r"^(?:附|參考|相關|名詞|延伸|資源|來源)|知識融合|術語|詞彙")


def markdown_rows(body: str, *, money: bool = False) -> list[tuple[str, int, str]]:
    """[(小節, 行號, 原句)]。略過 frontmatter、程式碼、表格、圖說、看圖說明、附錄與系統生成的融合區塊。
    money：$ 是錢號而不是公式（投資筆記）。"""
    lines, rows, seen = body.split("\n"), [], set()
    start = lines.index("---", 1) + 1 if lines[0] == "---" and "---" in lines[1:] else 0
    section, skip_level, fence = "開頭", 0, False
    for no, line in enumerate(lines[start:], start):
        if line.startswith("<!--fusion:start"):
            break
        if re.match(r"\s*(?:```|~~~)", line):
            fence = not fence
            continue
        if fence:
            continue
        if heading := re.match(r"(#+)\s+(.+)", line):
            level = len(heading[1])
            if skip_level and level > skip_level:
                continue
            section = heading[2].strip()
            skip_level = level if _SKIP_SECTION.search(section) else 0
            continue
        text = line[_BULLET.match(line).end():].rstrip("\\ ")
        if skip_level or not text or text[0] in "|<!" or re.match(r"\*[^*]", text) or _GUIDE.match(text):
            continue
        for match in _SENTENCE.finditer(text):
            sentence = match[0].strip()
            if (8 <= len(plain(sentence)) <= 260 and sentence.count("**") % 2 == 0 and "*" not in plain(sentence)
                    and not _MARKUP.search(sentence) and not re.search(r"\$(?!\d)" if money else r"\$", sentence)
                    and sentence not in seen):
                seen.add(sentence)
                rows.append((section, no, sentence))
    return rows
