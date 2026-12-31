import { expect, test } from 'vitest';
import { parseDigest, priceChapter, slugOf, sourceOf } from './digest';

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

test('並列標籤靠齊，分組和佐證仍保留巢狀清單', () => {
    const note = `## 三、MSI
- **市場地位**：多年合約
- **AI 整合**：即時翻譯
    - **AI 助理限制**：訂閱上限
    - **戰略意義**：留住客戶
- **短線策略**：
    - **進場**：看條件
    - **停損**：看收盤
- **研究**：兩個基準
    - 研究一
    - 研究二`;
    const body = parseDigest(note).chapters[0].body;
    expect(body.split('\n').filter(l => l.startsWith('- '))).toHaveLength(6);
    expect(body).toContain('\n- **AI 助理限制**：訂閱上限\n- **戰略意義**：留住客戶');
    expect(body).toContain('\n    - **進場**：看條件\n    - **停損**：看收盤');
    expect(body).toContain('\n    - 研究一\n    - 研究二');
});

test('price chart prefers the trade overview and falls back to a legacy strategy or the appendix', () => {
    const { chapters } = parseDigest('## 一、操作策略\n短線\n## 操作速覽\n表格\n## 風險與疑點\n風險');
    expect(priceChapter(chapters)).toBe(1);
    expect(priceChapter(chapters.slice(0, 1))).toBe(0);
    expect(priceChapter(chapters.slice(2))).toBe(-1);
    expect(priceChapter([])).toBe(-1);
});

test('legacy TL;DR trade bullets appear once above the chart without duplicating an existing overview', () => {
    const text = '## TL;DR\n- **操作建議**：\n    - **短期**：看財報\n    - **長期**：追蹤租金\n## 五、投資框架\n說明';
    const note = parseDigest(text);
    expect(note.chapters[0].title).toBe('操作速覽');
    expect(note.chapters[0].body).toBe('- **短期**：看財報\n- **長期**：追蹤租金');
    expect(note.tldr.extras).toEqual([]);
    expect(priceChapter(note.chapters)).toBe(0);
    expect(priceChapter(note.chapters.slice(1))).toBe(0);
    expect(parseDigest(text+'\n## 操作速覽\n原表').chapters).toHaveLength(2);
});
