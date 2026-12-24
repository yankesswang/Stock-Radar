// 影片作者畫在圖上的支撐／壓力區：一個區間是一塊橫向色帶，不是一條線。
// 紅＝壓力、綠＝支撐（跟全站一致），越強的區間顏色越深。

export const GRADES = { 1: '小', 2: '中', 3: '強', 4: '超強' };
export const bandName = (b) => `${b.low}–${b.high}`;

const RGB = { support: '52,211,153', resistance: '248,113,113' };
const ALPHA = { 1: 0.08, 2: 0.13, 3: 0.19, 4: 0.27 };

const LINE = 17;        // 標籤行距

export function spread(items, height) {
    const rows = [...items].sort((a, b) => a.y - b.y);
    rows.forEach((r, i) => { r.y = Math.max(r.y, i ? rows[i - 1].y + LINE : LINE / 2); });
    for (let i = rows.length - 1; i >= 0; i--) {
        rows[i].y = Math.min(rows[i].y, i === rows.length - 1 ? height - LINE / 2 : rows[i + 1].y - LINE);
    }
    return rows;
}

// 「壓力 180–194 強 +33.4%」；沒給現價就不寫距離
export function bandLabel(b, price) {
    const gap = !price ? '' : price >= b.low && price <= b.high ? '現價在這區'
        : (d => `${d > 0 ? '+' : '−'}${Math.abs(d).toFixed(1)}%`)(((price < b.low ? b.low : b.high) / price - 1) * 100);
    return [b.side === 'support' ? '支撐' : '壓力', bandName(b), GRADES[b.strength], gap].filter(Boolean).join(' ');
}

class Bands {
    constructor(bands, price, align) {
        this.align = align;
        this.bands = bands;
        this.price = price;
        this.views = [{ zOrder: () => 'bottom', renderer: () => ({ draw: target => this.draw(target) }) }];
    }

    attached({ series }) { this.series = series; }

    paneViews() { return this.views; }

    draw(target) {
        target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
            const drawn = [];
            this.bands.forEach(b => {
                const top = this.series.priceToCoordinate(b.high);
                const bottom = this.series.priceToCoordinate(b.low);
                if (top == null || bottom == null || bottom < 0 || top > mediaSize.height) return;
                ctx.fillStyle = `rgba(${RGB[b.side]},${ALPHA[b.strength] ?? 0.1})`;
                ctx.fillRect(0, top, mediaSize.width, Math.max(bottom - top, 1));
                drawn.push({ ...b, y: (Math.max(top, 0) + Math.min(bottom, mediaSize.height)) / 2 });
            });
            // 每一區都要有標籤：擠在一起就往下推開，推到底再往上收；墊一塊頁面底色，壓在 K 棒上也讀得到
            const css = getComputedStyle(document.documentElement);
            ctx.font = '600 12px sans-serif';
            ctx.textBaseline = 'middle';
            spread(drawn, mediaSize.height).forEach(b => {
                const text = bandLabel(b, this.price);
                ctx.globalAlpha = 0.88;
                ctx.fillStyle = css.getPropertyValue('--color-surface');
                const width = ctx.measureText(text).width + 8;
                const x = this.align === 'right' ? mediaSize.width - width - 4 : 4;
                ctx.fillRect(x, b.y - 8, width, 16);
                ctx.globalAlpha = 1;
                ctx.fillStyle = css.getPropertyValue(b.side === 'support' ? '--accent-success' : '--accent-danger');
                ctx.fillText(text, x + 4, b.y);
            });
        });
    }
}

// 只畫兩次以上讀數一致的區間；離現價太遠的本來就在畫面外，不用另外處理
export const confirmedBands = (stock) => (stock?.bands || []).filter(b => b.confirmed);

// 後端 level_engine 算的價位區；舊格式（只有單一價位）回 null，照舊畫水平線
const tidy = (v) => Number(v.toFixed(v >= 200 ? 0 : v >= 20 ? 1 : 2));
export function zoneBands(sr) {
    const all = ['support', 'resistance'].flatMap(side => (sr?.[side] || []).map(z => ({ ...z, side })));
    if (!all.length || all.some(z => !z.why)) return null;
    return { bands: all.map(z => ({ ...z, low: tidy(z.low), high: tidy(z.high), confirmed: true })) };
}

export function drawBands(series, stock, price, align = 'left') {
    const bands = confirmedBands(stock);
    if (bands.length) series.attachPrimitive(new Bands(bands, price, align));
}

export const confirmedTriggers = (stock) => (stock?.triggers || []).filter(t => t.confirmed);

// 指數有走勢圖，但沒有個股頁和基本面
export const INDEXES = new Set(['SPX', 'NDX', 'SOX', 'DJI', 'VIX']);
