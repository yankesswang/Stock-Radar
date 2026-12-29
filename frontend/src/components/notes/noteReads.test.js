import { expect, test } from 'vitest';
import { financeReadKey } from './noteReads';

test('同一篇投資筆記在清單與閱讀頁算出同一個 key', () => {
    expect(financeReadKey({ url: 'https://A.example/p/x/?utm=1#top' })).toBe('finance:https://a.example/p/x');
    expect(financeReadKey({ url: 'https://a.example/p/x' })).toBe('finance:https://a.example/p/x');
    expect(financeReadKey({ url: '', title: '標題' })).toBe('finance:標題');
});
