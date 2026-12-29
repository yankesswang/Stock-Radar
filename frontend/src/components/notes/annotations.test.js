import { expect, test } from 'vitest';
import { annotate } from './annotations';

test('inserts after intact tables and nested lists, in reading order', () => {
    const body = '| 名稱 | 數字 |\n|---|---|\n| BB | 1 |\n| MSI | 2 |\n\n- 公司\n  - 營收\n  - 利潤\n- 下一項';
    const findings = [{ anchor: '- 營收' }, { anchor: '| BB | 1 |' }, { text: '其他' }];
    const check = { tickers: [{ ticker: 'BB', findings }] };
    const { parts: [parts], appendix } = annotate([{ body }], check);
    expect(parts.map(p => p.text).join('')).toBe(body);
    expect(parts[0].text).toContain('| MSI | 2 |');
    expect(parts[0].notes[0].findings).toEqual([findings[1]]);
    expect(parts[1].text).toContain('  - 利潤');
    expect(parts[1].notes[0].findings).toEqual([findings[0]]);
    expect(appendix.tickers[0].findings).toEqual([findings[2]]);
    expect(check.tickers[0].findings).toHaveLength(3);
});

test('ambiguous and missing anchors stay in appendix, verified quotes retain the audit', () => {
    const findings = [{ anchor: '重複' }, { anchor: '已移除' }];
    const claims = [{ quote: '去年同期 7.33 億美元', verdict: 'match' }];
    const check = { tickers: [{ ticker: 'MSI', findings, claims }] };
    const { parts, appendix } = annotate([{ body: '重複\n\n去年同期 **7.33 億美元**' }, { body: '重複' }], check);
    expect(appendix).toEqual(check);
    expect(parts[0][0].notes[0].claims).toEqual(claims);
    expect(parts[1][0].notes).toEqual([]);
});

test('unchecked notes retain the original markdown', () => {
    expect(annotate([{ body: '原文' }], null).parts).toEqual([[{ text: '原文', notes: [] }]]);
});
