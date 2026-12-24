import { expect, test } from 'vitest';
import { bandLabel, spread, zoneBands } from './priceBands';

test('標籤寫出方向、區間、強度和離現價多遠', () => {
    const b = { low: 180, high: 194, side: 'resistance', strength: 3 };
    expect(bandLabel(b, 134.93)).toBe('壓力 180–194 強 +33.4%');
    expect(bandLabel(b, 185)).toBe('壓力 180–194 強 現價在這區');
    expect(bandLabel({ ...b, side: 'support' }, 200)).toBe('支撐 180–194 強 −3.0%');
    expect(bandLabel(b)).toBe('壓力 180–194 強');
});

test('擠在一起的標籤會推開，而且不超出圖', () => {
    const y = spread([{ y: 100 }, { y: 98 }, { y: 102 }, { y: 2 }], 110).map(r => r.y);
    y.slice(1).forEach((v, i) => expect(v - y[i]).toBeGreaterThanOrEqual(17));
    expect(y[0]).toBeGreaterThanOrEqual(8);
    expect(y[3]).toBeLessThanOrEqual(110 - 8);
});

test('後端價位區轉成色帶；舊格式照舊畫線', () => {
    const z = { price: 230.4, low: 227.13, high: 233.71, strength: 3, why: ['整數關卡'] };
    expect(zoneBands({ support: [z], resistance: [] }).bands[0]).toMatchObject({ side: 'support', low: 227, high: 234, confirmed: true });
    expect(zoneBands({ support: [{ price: 1, touches: 2 }], resistance: [] })).toBeNull();
    expect(zoneBands({ support: [], resistance: [] })).toBeNull();
});
