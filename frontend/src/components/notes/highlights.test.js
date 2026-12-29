import { expect, test } from 'vitest';
import { describe as mark, locate, MAX_LENGTH } from './highlights';

const text = '第一段說算力需求大增。第二段說算力需求下降。';

test('同一句出現兩次，靠前後文找回選的那一句', () => {
    const second = text.lastIndexOf('算力需求');
    const saved = mark(text, second, second + 4);
    expect(saved).toMatchObject({ text: '算力需求', start: second });
    expect(locate(text, saved)).toBe(second);
    expect(locate(`前面多了一整段新的內容。${text}`, saved)).toBe(second + 12);
});

test('前後文都一樣時取離原位置最近的', () => {
    expect(locate('甲乙甲乙甲乙', { text: '乙', prefix: '', suffix: '', start: 3 })).toBe(3);
});

test('原文已經不在就不標', () => {
    expect(locate('整篇重寫了', mark(text, 4, 8))).toBe(-1);
});

test('頭尾空白不算，空選取與過長的不收', () => {
    expect(mark('a  bc  d', 1, 7)).toMatchObject({ text: 'bc', start: 3 });
    expect(mark('a   b', 1, 4)).toBeNull();
    expect(mark('x'.repeat(MAX_LENGTH + 1), 0, MAX_LENGTH + 1)).toBeNull();
});
