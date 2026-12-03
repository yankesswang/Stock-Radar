#!/usr/bin/env python3
"""Structural coverage of synthesis-v2 reports, not a factual/semantic audit.

Each required topic must have a named section with substantive text. This stops
length-only edits dropping growth/outlook/competition; sources and calculations
still need to be checked by the author against the underlying documents.
"""
import re

TOPICS = (
    ('history', '歷史趨勢', r'^###\s+(?:1\.\d+\s+)?歷史趨勢'),
    ('growth', '成長來源與商業模式', r'^###\s+2\.1\s+成長來源與商業模式'),
    ('profitability', '獲利品質與規模效應', r'^###\s+2\.2\s+獲利品質與規模效應'),
    ('cash', '現金流與資金需求', r'^###\s+2\.3\s+現金流與資金需求'),
    ('outlook', '展望與催化事件', r'^###\s+2\.4\s+展望與催化事件'),
    ('competition', '競爭與執行條件', r'^###\s+2\.5\s+競爭與執行條件'),
    ('thesis', '論點檢視', r'^##\s+3\.\s+論點檢視'),
    ('valuation', '估值', r'^##\s+4\.\s+估值'),
    ('decision', '部位與操作', r'^##\s+5\.\s+.*操作'),
    ('tracking', '風險與論點追蹤', r'^##\s+6\.\s+.*論點追蹤'),
)


def check(text):
    # Exclude frontmatter, reference lists, quoted source excerpts and code. A
    # pasted checklist or source attachment cannot stand in for main analysis.
    if text.startswith('---\n'):
        text = text.split('---', 2)[-1]
    text = re.split(r'^## (?:相關筆記|資料來源|來源|參考|附件)', text, maxsplit=1, flags=re.M)[0]
    text = re.sub(r'^```[^\n]*\n.*?^```[^\n]*$', '', text, flags=re.M | re.S)
    text = re.sub(r'^>.*$', '', text, flags=re.M)
    headings = list(re.finditer(r'^(#{1,6})\s+(.+)$', text, re.M))
    result = []
    for topic, label, pattern in TOPICS:
        match = next((h for h in headings if re.match(pattern, h[0])), None)
        chars = 0
        if match:
            # Include genuine child subsections, but never borrow analysis
            # from the next sibling topic or later top-level chapter.
            end = next((h.start() for h in headings if h.start() > match.start()
                        and len(h[1]) <= len(match[1])), len(text))
            content = text[match.end():end]
            content = re.sub(r'!?\[\[[^\]]+\]\]|https?://\S+', '', content)
            chars = len(re.findall(r'[\u4e00-\u9fff]', content))
        result.append({'id': topic, 'topic': label, 'heading': match[0] if match else None,
                       'cjk_characters': chars, 'status': 'present' if chars >= 40 else 'missing_or_thin'})
    return result
