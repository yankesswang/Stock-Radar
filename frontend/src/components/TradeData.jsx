import { createContext, useContext, useEffect, useState } from 'react';
import axios from '../lib/apiClient';

// 「操作速覽」每檔旁邊的市場數據。沒有 Provider 的地方（影片、報告）只顯示清單。
const Board = createContext(null);

const signed = (v) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}%`;
const tone = (v) => ({ color: v > 0 ? 'var(--color-positive)' : v < 0 ? 'var(--color-negative)' : undefined });
const day = (iso) => iso.slice(5).replace('-', '/');

const FACTS = [
    ['since', '發文後', r => <b style={tone(r.since)}>{signed(r.since)}</b>],
    ['from_high', '距高點', r => <b>{signed(r.from_high)}</b>],
    ['earnings', '財報', r => <b>{day(r.earnings)}</b>],
];

export function TradeBoard({ tickers, since, children }) {
    const [items, setItems] = useState(null);
    const key = tickers.join(',');
    useEffect(() => {
        if (!key) return undefined;
        let stale = false;
        axios.get('/api/finance-digest/board', { params: { tickers: key, since } })
            .then(r => { if (!stale) setItems(r.data.items); }).catch(() => {});       // 抓不到就只有作者的內容
        return () => { stale = true; };
    }, [key, since]);
    return <Board.Provider value={items}>{children}</Board.Provider>;
}

// data-live：數字每天變，螢光筆定位時不算內文
export function TradeHead() {
    const dates = Object.values(useContext(Board) || {}).map(r => r.as_of).sort();
    return dates.length > 0 && <p className="trade-head" data-live>股價為 {day(dates[dates.length - 1])} 收盤</p>;
}

export function TradeQuote({ ticker }) {
    const row = useContext(Board)?.[ticker];
    return row ? (
        <span className="trade-quote" data-live>
            {row.price.toFixed(2)}{row.change != null && <small style={tone(row.change)}>{signed(row.change)}</small>}
        </span>
    ) : null;
}

export function TradeFacts({ ticker }) {
    const row = useContext(Board)?.[ticker];
    const facts = row ? FACTS.filter(([key]) => row[key] != null) : [];
    return facts.length > 0 && (
        <div className="trade-facts" data-live>{facts.map(([key, label, show]) => <span key={key}>{label} {show(row)}</span>)}</div>
    );
}
