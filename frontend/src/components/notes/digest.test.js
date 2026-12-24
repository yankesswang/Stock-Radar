import { expect, test } from 'vitest';
import { parseDigest, slugOf, sourceOf } from './digest';

const NOTE = `> 📖 來源：Market Viewpoint（2026-12-22）｜[原文](https://x.com/p/a)

## TL;DR

- **核心主張**：估值具吸引力。
- **重要數字**：
  - NVDA：約 8 倍
  - TSLA：2.3%

## 一、輝達：估值底線

### 1-1 股價腰斬
內文 $38.7B$

## 風險與疑點
- 一條
`;

test('拆成摘要和章節', () => {
    const n = parseDigest(NOTE);
    expect([n.source, n.date]).toEqual(['Market Viewpoint', '2026-12-22']);
    expect(n.tldr).toEqual({ lead: '估值具吸引力。', extras: [['重要數字', '- NVDA：約 8 倍\n- TSLA：2.3%']] });
    expect(n.chapters.map(c => c.title)).toEqual(['輝達：估值底線', '風險與疑點']);
    expect(n.chapters[0].outline).toEqual(['股價腰斬']);
    expect(n.chapters[0].body).toContain('$38.7B');
    expect(n.chapters[0].body).not.toContain('$38.7B$');
});

test('沒有標題的舊筆記內容不會不見', () => {
    expect(parseDigest('只有一段文字').chapters).toEqual([{ title: '前言', body: '只有一段文字', outline: [] }]);
});

test('引言框多包的一層拿掉', () => {
    const body = parseDigest('## 一、甲\n> 💡 **> **投資含義**：變少。**\n> ❝ **> 「很低」**').chapters[0].body;
    expect(body).toBe('> 💡 **投資含義**：變少。\n> ❝ 「很低」');
});

test('網址和來源', () => {
    expect(slugOf({ url: 'https://a.substack.com/p/ai-784?x=1' })).toBe('ai-784');
    expect(slugOf({ title: '沒網址' })).toBe('沒網址');
    expect(sourceOf({ url: 'https://mviewpoint.substack.com/p/a' })).toBe('mviewpoint');
});
