import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight } from 'lucide-react';
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, CrosshairMode } from 'lightweight-charts';
import axios from '../lib/apiClient';
import Theme from '../theme';
import { confirmedTriggers, drawBands, INDEXES } from './priceBands';

// 筆記上方的走勢圖：這篇講的每一檔都能切，標出發文那天和作者的進出場價，
// 並連到個股的基本面頁。沒查證過的筆記也有圖，只是沒有作者價位線。

const RANGES = [['1 個月', 21], ['3 個月', 63], ['6 個月', 126], ['1 年', 260]];
const MAX_TICKERS = 8;
const BASE = import.meta.env.BASE_URL.replace(/\/$/, '');

// 主題色是 oklch，lightweight-charts 只認 rgb／hex：畫一個像素再讀回來
const css = (name) => {
    const ctx = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d', { willReadFrequently: true });
    ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
    return `rgb(${r}, ${g}, ${b})`;
};
const palette = () => ({
    text: css('--text-secondary'), up: css('--accent-success'), down: css('--accent-danger'), accent: css('--accent-cyan'),
    amber: css('--accent-amber'), grid: 'rgba(148,163,184,0.18)',
});

function levelsOf(check, ticker, stock) {
    // CTA（趨勢追蹤基金）會自動進場的點位，影片裡直接寫出來的
    const rows = confirmedTriggers(stock).map(t => ({ price: t.price, title: `CTA 買盤 ${t.size}`, tone: 'amber' }));
    (check?.tickers?.find(t => t.ticker === ticker)?.levels || []).forEach(lv => {
        const who = lv.horizon || '';
        if (lv.entry) rows.push({ price: lv.entry, title: `${who}進場`, tone: 'accent' });
        if (lv.stop) rows.push({ price: lv.stop, title: `${who}停損`, tone: 'down' });
        (lv.targets || []).forEach(t => rows.push({ price: t.price, title: `${who}停利`, tone: 'up' }));
    });
    return rows;
}

function Chart({ bars, range, noteDate, levels, bands }) {
    const host = useRef(null);
    const [, redraw] = useState(0);
    useEffect(() => {
        const onTheme = () => redraw(n => n + 1);
        window.addEventListener(Theme.EVENT, onTheme);
        return () => window.removeEventListener(Theme.EVENT, onTheme);
    }, []);
    const theme = Theme.resolved();

    useEffect(() => {
        const c = palette();
        const chart = createChart(host.current, {
            autoSize: true,
            layout: { background: { type: ColorType.Solid, color: 'transparent' }, textColor: c.text, fontSize: 12, attributionLogo: false },
            grid: { vertLines: { visible: false }, horzLines: { color: c.grid } },
            rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.12, bottom: 0.08 } },
            timeScale: { borderColor: c.grid, fixLeftEdge: true },
            crosshair: { mode: CrosshairMode.Magnet },
            localization: { locale: 'zh-TW', dateFormat: 'yyyy/MM/dd' },
            // 頁面要能照常捲動，滾輪不能被圖吃掉
            handleScroll: { mouseWheel: false, vertTouchDrag: false },
            handleScale: { mouseWheel: false },
        });
        const series = chart.addSeries(CandlestickSeries, {
            upColor: c.up, downColor: c.down, borderVisible: false, priceFormat: { type: 'custom', minMove: 0.01, formatter: v => v.toFixed(2) }, wickUpColor: c.up, wickDownColor: c.down,
            // 作者的停利停損可能在畫面外，一起算進高低範圍才看得到
            autoscaleInfoProvider: (original) => {
                const res = original();
                if (!res?.priceRange) return res;
                const { minValue: lo, maxValue: hi } = res.priceRange;
                const near = levels.map(l => l.price).filter(p => p > lo * 0.6 && p < hi * 1.6);
                return { ...res, priceRange: { minValue: Math.min(lo, ...near), maxValue: Math.max(hi, ...near) } };
            },
        });
        series.setData(bars);
        drawBands(series, bands, bars[bars.length - 1]?.close);
        levels.forEach(l => series.createPriceLine({ price: l.price, color: c[l.tone], lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: l.title }));
        // 右邊留白給價位標籤，不要蓋住最近的 K 棒；窄螢幕標籤占的比例更大
        const labelRoom = host.current.clientWidth < 500 ? 0.3 : 0.12;
        const posted = noteDate && [...bars].reverse().find(b => b.time <= noteDate);
        if (posted) createSeriesMarkers(series, [{ time: posted.time, position: 'aboveBar', shape: 'arrowDown', color: c.amber, text: '發文' }]);
        chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, bars.length - range), to: bars.length + (levels.length ? range * labelRoom : 1) });
        return () => chart.remove();
    }, [bars, range, noteDate, levels, bands, theme]);

    return <div ref={host} className={`w-full ${bands ? 'h-[22rem] sm:h-[28rem]' : 'h-64 sm:h-72'}`} />;
}

// drawn：影片作者畫的支撐壓力（chart_levels）
export default function NotePrice({ tickers, noteDate, check, drawn }) {
    const list = tickers.slice(0, MAX_TICKERS);
    const [ticker, setTicker] = useState(list[0]);
    const [range, setRange] = useState(126);
    const [prices, setPrices] = useState({});       // ticker → { bars } | { error }
    const [listed, setListed] = useState({});       // ticker → Stock-Radar 有沒有收錄
    const bands = drawn?.find(s => s.symbol === ticker);
    const levels = useMemo(() => levelsOf(check, ticker, bands), [check, ticker, bands]);      // 參考要穩定，不然每次 render 整張圖重建
    const got = prices[ticker];

    useEffect(() => {
        if (prices[ticker]) return undefined;
        let stale = false;
        const keep = (set, value) => { if (!stale) set(prev => ({ ...prev, [ticker]: value })); };
        axios.get(`/api/finance-digest/prices/${ticker}`).then(r => keep(setPrices, r.data))
            .catch(e => keep(setPrices, { error: e.response?.status === 404 ? `查不到 ${ticker} 的股價` : '股價來源暫時沒有回應，可能是 Yahoo 限流' }));
        if (!INDEXES.has(ticker)) axios.get(`/api/valuations/${ticker}/history`).then(r => keep(setListed, r.data.length > 0)).catch(() => keep(setListed, true));
        return () => { stale = true; };
    }, [ticker, prices]);

    const bars = got?.bars;
    const last = bars?.[bars.length - 1];
    const change = bars?.length > 1 ? (last.close / bars[bars.length - 2].close - 1) * 100 : null;
    const page = `${BASE}/stock/${ticker}`;
    const link = 'inline-flex items-center gap-1 text-[13px] text-[var(--accent-cyan)] hover:underline';

    return (
        <section aria-label="股價走勢" className="card card-flat !p-0 min-w-0">
            <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-[var(--color-rule)] px-4 py-3 sm:px-6">
                {list.length > 1 ? (
                    <div role="group" aria-label="選擇個股" className="flex flex-wrap gap-1.5">
                        {list.map(t => (
                            <button key={t} type="button" aria-pressed={t === ticker} onClick={() => setTicker(t)}
                                className={`rounded-[var(--radius-control)] border px-2.5 py-1 font-mono text-[13px] font-semibold ${t === ticker
                                    ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)]' : 'border-[var(--color-rule)] text-[var(--color-muted)]'}`}>{t}</button>
                        ))}
                    </div>
                ) : <h2 className="text-[15px] font-semibold">{ticker} 股價走勢</h2>}
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                    {listed[ticker] === false && (
                        <a href={page} target="_blank" rel="noreferrer" className={link} title="Stock-Radar 還沒收錄這檔，打開後會自動抓資料並加入股票清單">
                            抓取基本面（會加入清單）<ArrowUpRight size={14} aria-hidden="true" />
                        </a>
                    )}
                    {listed[ticker] && (
                        <>
                            <a href={`${page}/statistics`} target="_blank" rel="noreferrer" className={link}>基本面<ArrowUpRight size={14} aria-hidden="true" /></a>
                            <a href={page} target="_blank" rel="noreferrer" className={link}>個股頁<ArrowUpRight size={14} aria-hidden="true" /></a>
                        </>
                    )}
                </div>
            </header>
            <div className="px-4 pb-4 pt-3 sm:px-6">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <p className="flex items-baseline gap-2 tabular-nums">
                        <b className="text-[22px] font-semibold tracking-tight">{last ? last.close.toFixed(2) : '—'}</b>
                        {change != null && (
                            <span className="text-sm font-medium" style={{ color: change >= 0 ? 'var(--color-positive)' : 'var(--color-negative)' }}>
                                {Math.abs(change) < 0.05 ? '' : change > 0 ? '+' : '−'}{Math.abs(change).toFixed(1)}%
                            </span>
                        )}
                        {last && <span className="text-[13px] text-[var(--color-muted)]">{last.time.slice(5).replace('-', '/')}</span>}
                    </p>
                    <div role="group" aria-label="期間" className="flex gap-1">
                        {RANGES.map(([label, n]) => (
                            <button key={n} type="button" aria-pressed={n === range} onClick={() => setRange(n)}
                                className={`whitespace-nowrap rounded-[var(--radius-control)] px-2 py-1 text-[13px] ${n === range
                                    ? 'bg-[var(--color-accent-soft)] font-semibold' : 'text-[var(--color-muted)]'}`}>{label}</button>
                        ))}
                    </div>
                </div>
                {bars ? <Chart bars={bars} range={range} noteDate={noteDate} levels={levels} bands={bands} />
                    : (
                        <div role="status" className="flex h-64 flex-col items-center justify-center gap-3 text-sm text-[var(--color-muted)] sm:h-72">
                            <p>{got?.error || '載入走勢中…'}</p>
                            {got?.error && (
                                <button type="button" onClick={() => setPrices(prev => ({ ...prev, [ticker]: undefined }))}
                                    className="rounded-[var(--radius-control)] border border-[var(--color-rule)] px-3 py-1 text-[13px] text-[var(--color-ink)]">再試一次</button>
                            )}
                        </div>
                    )}
            </div>
        </section>
    );
}
