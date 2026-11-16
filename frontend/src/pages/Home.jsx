import { useEffect, useMemo, useState } from 'react';
import axios from '../lib/apiClient';
import { TrendingUp, TrendingDown, Activity, RefreshCw, AlertTriangle, Globe2 } from 'lucide-react';
import { Link } from 'wouter';
import { useExtendedQuotes } from '../components/useExtendedQuotes';
import ExtendedQuoteBadge from '../components/ExtendedQuote';
import SectorPulse from '../components/SectorPulse';

// ── SVG Sparkline (inline, no ResizeObserver dependency) ─────────────────────
function Sparkline({ data, positive, height = 56, label = '價格走勢' }) {
  if (!data || data.length < 2) return <div style={{ height }} role="img" aria-label={`${label}：資料不足`} />;
  const W = 300, H = height;
  const closes = data.map(d => d.close);
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const range = max - min || 1;
  const pad = 4;

  const pts = closes.map((c, i) => {
    const x = (i / (closes.length - 1)) * W;
    const y = H - pad - ((c - min) / range) * (H - pad * 2);
    return [x, y];
  });

  const linePts  = pts.map(([x, y]) => `${x},${y}`).join(' ');
  const areaPts  = [
    `0,${H}`,
    ...pts.map(([x, y]) => `${x},${y}`),
    `${W},${H}`,
  ].join(' ');

  const stroke = positive ? 'var(--color-positive)' : 'var(--color-negative)';
  const fill   = positive ? 'var(--color-positive-soft)' : 'var(--color-negative-soft)';

  return (
    <svg
      role="img"
      aria-label={label}
      width="100%"
      height={H}
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      style={{ display: 'block' }}
    >
      <polygon points={areaPts} fill={fill} />
      <polyline
        points={linePts}
        fill="none"
        stroke={stroke}
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export default function Home() {
  const [market, setMarket]       = useState(null);
  const [marketLoading, setML]    = useState(true);
  const [marketError, setME]      = useState('');
  const [macro, setMacro]         = useState(null);
  const [macroLoading, setMacroL] = useState(true);
  const [macroError, setMacroE]   = useState('');

  const loadAll = (bust = false) => {
    setML(true); setME('');
    const mReq = bust
      ? axios.delete('/api/market/cache').then(() => axios.get('/api/market/overview'))
      : axios.get('/api/market/overview');
    mReq.then(r => setMarket(r.data))
        .catch(e => setME(e?.response?.data?.detail || 'Failed to load'))
        .finally(() => setML(false));

    setMacroL(true); setMacroE('');
    const macReq = bust
      ? axios.delete('/api/macro/cache').then(() => axios.get('/api/macro/overview'))
      : axios.get('/api/macro/overview');
    macReq.then(r => setMacro(r.data))
          .catch(() => { setMacro(null); setMacroE('總經資料暫時無法載入。'); })
          .finally(() => setMacroL(false));
  };

  useEffect(() => { loadAll(); }, []);

  return (
    <div className="container space-y-6 py-4 lg:py-6">
      <header className="grid gap-2 border-b border-[var(--color-rule)] pb-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold tracking-[-0.03em] sm:text-3xl">Market workbench</h1>
          <p className="mt-1 max-w-[65ch] text-sm text-[var(--color-muted)]">大盤、板塊與總經訊號集中在同一個決策畫面。</p>
        </div>
        <span className="font-mono text-xs text-[var(--color-muted)]">LIVE MARKET CONTEXT</span>
      </header>
      <MarketOverview
        data={market} loading={marketLoading} error={marketError}
        onRefresh={() => loadAll(true)}
      />
      <SectorPulse />
      <MacroSection data={macro} loading={macroLoading} error={macroError} onRetry={() => loadAll(true)} />
    </div>
  );
}

// ── Market Overview ───────────────────────────────────────────────────────────

const MARKET_GROUPS = [
  { label: 'Equities',             symbols: ['SPY', 'QQQ', 'IWM', '^DJI'] },
  { label: 'Risk / Vol · Crypto',  symbols: ['^VIX', 'BTC-USD', 'ETH-USD'] },
  { label: 'Macro',                symbols: ['GLD', 'TLT', 'UUP'] },
];

function MarketOverview({ data, loading, error, onRefresh }) {
  const items   = data?.items || [];
  const summary = data?.summary || {};
  const tone    = summary.tone || 'mixed';

  const itemMap = useMemo(() => {
    const m = {};
    items.forEach(i => { m[i.symbol] = i; });
    return m;
  }, [items]);

  const extended = useExtendedQuotes(useMemo(() => items.map(i => i.symbol), [items]));

  const validItems  = items.filter(i => i.ok && i.change_pct != null);
  const biggestMove = useMemo(() => {
    if (!validItems.length) return null;
    return [...validItems].sort((a, b) => Math.abs(b.change_pct) - Math.abs(a.change_pct))[0];
  }, [validItems]);

  const toneLabel = tone === 'risk_on' ? 'Risk-on ↑' : tone === 'risk_off' ? 'Risk-off ↓' : 'Mixed';
  const toneBg = tone === 'risk_on'
    ? 'bg-[var(--color-positive-soft)] text-[var(--color-positive)] border-[var(--color-positive)]'
    : tone === 'risk_off'
      ? 'bg-[var(--color-negative-soft)] text-[var(--color-negative)] border-[var(--color-negative)]'
      : 'bg-[var(--color-warning-soft)] text-[var(--color-warning)] border-[var(--color-warning)]';

  return (
    <section aria-labelledby="market-overview-title" className="rounded-[var(--radius-panel)] border border-[var(--color-rule)] bg-[var(--color-surface)] p-4 sm:p-5">
      <div className="mb-5 flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2.5">
          <h2 id="market-overview-title" className="flex items-center gap-2 rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-paper-2)] px-3 py-1 text-xs font-semibold text-[var(--color-ink-2)]">
            <Activity size={12} />
            大盤狀態
          </h2>
          <span aria-live="polite" className={`rounded-[var(--radius-control)] border px-3 py-1 text-xs font-bold ${toneBg}`}>
            {toneLabel}
          </span>
          {biggestMove && (
            <span className="hidden sm:inline text-xs text-[var(--text-muted)]">
              最大波動：<span className="font-semibold text-[var(--text-primary)]">{biggestMove.label}</span>
              <span className={`ml-1 font-bold ${biggestMove.change_pct >= 0 ? 'text-[var(--accent-success)]' : 'text-[var(--accent-danger)]'}`}>
                {fmtPct(biggestMove.change_pct)}
              </span>
            </span>
          )}
        </div>
        <div className="flex items-center gap-3">
          {data?.fetched_at && (
            <span className="text-[10px] text-[var(--text-muted)]">{formatFetchedAt(data.fetched_at)}</span>
          )}
          <button onClick={onRefresh} disabled={loading} aria-busy={loading} className="btn btn-ghost px-3 py-1.5 text-xs">
            <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div role="alert" className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-control)] border border-[var(--color-negative)] bg-[var(--color-negative-soft)] px-4 py-2.5 text-sm text-[var(--color-negative)]">
          <span>{error}</span>
          <button type="button" onClick={onRefresh} className="btn border border-current bg-transparent px-3 py-1.5 text-xs">重試</button>
        </div>
      )}

      <div className="space-y-4">
        {MARKET_GROUPS.map(group => {
          const groupItems = group.symbols.map(s => itemMap[s]).filter(Boolean);
          if (!groupItems.length && !loading) return null;
          const cols = group.symbols.length >= 4
            ? 'grid-cols-2 sm:grid-cols-4'
            : 'grid-cols-2 sm:grid-cols-3';
          return (
            <div key={group.label}>
              <p className="text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)] mb-2">
                {group.label}
              </p>
              <div className={`grid gap-2.5 ${cols}`}>
                {loading && !items.length
                  ? group.symbols.map(s => <MarketSkeleton key={s} />)
                  : groupItems.map(item => (
                      <MarketCard
                        key={item.symbol}
                        item={item}
                        sparkData={item.sparkline}
                        extended={extended[item.symbol]}
                      />
                    ))
                }
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function MarketCard({ item, sparkData, extended }) {
  const pos      = (item.change_pct || 0) >= 0;
  const isVix    = item.symbol === '^VIX';
  const colorPos = isVix ? !pos : pos;

  return (
    <Link
      href={`/market/${encodeURIComponent(item.symbol)}`}
      aria-label={`${item.label} ${formatPrice(item)}，漲跌 ${fmtPct(item.change_pct)}`}
      className="block cursor-pointer rounded-[var(--radius-card)] border border-[var(--color-rule)] bg-[var(--color-paper)] px-4 pt-3.5 pb-2 transition-[border-color,background-color] duration-200 hover:border-[var(--color-rule-strong)] hover:bg-[var(--color-paper-2)]"
    >
      <div className="flex items-start justify-between gap-1 mb-2.5">
        <div>
          <p className="text-sm font-semibold text-[var(--text-primary)] leading-tight">{item.label}</p>
          <p className="font-mono text-[10px] text-[var(--text-muted)] mt-0.5">{item.symbol}</p>
        </div>
        <span className={`shrink-0 text-[9px] font-bold uppercase tracking-wide px-1.5 py-0.5 rounded-md
          ${item.asset_type === 'Volatility' ? 'bg-[rgba(217,119,6,0.1)] text-[var(--accent-amber)]'
          : item.asset_type === 'Crypto'     ? 'bg-[rgba(139,92,246,0.1)] text-[var(--accent-purple)]'
          : item.asset_type === 'Rates'      ? 'bg-[rgba(0,212,255,0.08)] text-[var(--accent-cyan)]'
          : item.asset_type === 'Commodity'  ? 'bg-[rgba(251,191,36,0.1)] text-[var(--accent-amber)]'
          :                                    'bg-[rgba(0,82,255,0.07)] text-[var(--text-muted)]'}`}>
          {item.asset_type}
        </span>
      </div>

      {!item.ok ? (
        <p className="text-sm text-[var(--text-muted)] pb-2">—</p>
      ) : (
        <>
          <p className="text-2xl font-bold font-mono tabular-nums tracking-tight text-[var(--text-primary)]">
            {formatPrice(item)}
          </p>
          <div className="mt-1 flex items-center gap-2 flex-wrap">
            <span className={`inline-flex items-center gap-0.5 text-sm font-bold
              ${colorPos ? 'text-[var(--accent-success)]' : 'text-[var(--accent-danger)]'}`}>
              {pos ? <TrendingUp size={12} /> : <TrendingDown size={12} />}
              {fmtPct(item.change_pct)}
            </span>
            {item.change != null && (
              <span className={`text-xs font-mono opacity-60 ${colorPos ? 'text-[var(--accent-success)]' : 'text-[var(--accent-danger)]'}`}>
                {item.change >= 0 ? '+' : ''}{Number(item.change).toFixed(2)}
              </span>
            )}
            {item.ytd_return_pct != null && (
              <span className="ml-auto text-[10px] text-[var(--text-muted)]">
                YTD <span className={`font-semibold ${item.ytd_return_pct >= 0 ? 'text-[var(--accent-success)]' : 'text-[var(--accent-danger)]'}`}>
                  {fmtPct(item.ytd_return_pct)}
                </span>
              </span>
            )}
          </div>
          {extended && (
            <div className="mt-1.5">
              <ExtendedQuoteBadge
                quote={extended}
                invert={isVix}
                upColor="var(--color-positive)"
                downColor="var(--color-negative)"
              />
            </div>
          )}
          <div className="-mx-2 mt-2 overflow-hidden rounded-b-xl">
            <Sparkline data={sparkData} positive={colorPos} height={56} label={`${item.label} 近期價格走勢`} />
          </div>
        </>
      )}
    </Link>
  );
}

function MarketSkeleton() {
  return (
    <div className="h-[116px] animate-pulse rounded-[var(--radius-card)] border border-[var(--color-rule)] bg-[var(--color-paper)] p-4">
      <div className="h-3 w-16 rounded bg-[var(--bg-tertiary)]" />
      <div className="mt-3 h-7 w-24 rounded bg-[var(--bg-tertiary)]" />
      <div className="mt-2 h-4 w-14 rounded-full bg-[var(--bg-tertiary)]" />
    </div>
  );
}

// ── Macro Section ─────────────────────────────────────────────────────────────

function MacroSection({ data, loading, error, onRetry }) {
  const items  = data?.items || [];
  const yc     = data?.yield_curve;
  const byType = (type) => items.filter(i => i.type === type && i.ok);

  return (
    <section aria-labelledby="macro-title" className="space-y-4 border-t border-[var(--color-rule)] pt-5">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-2">
          <Globe2 size={14} className="text-[var(--text-muted)]" />
          <h2 id="macro-title" className="text-sm font-semibold">Macro</h2>
        </div>
        {yc && (
          <div className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold
            ${yc.inverted_10y_3m
              ? 'text-[var(--accent-danger)] bg-[rgba(248,113,113,0.08)] border-[rgba(248,113,113,0.25)]'
              : 'text-[var(--accent-success)] bg-[rgba(52,211,153,0.06)] border-[rgba(52,211,153,0.2)]'}`}
          >
            {yc.inverted_10y_3m ? <AlertTriangle size={11} /> : <TrendingUp size={11} />}
            Yield curve {yc.inverted_10y_3m ? 'inverted' : 'normal'}
            &nbsp;·&nbsp;10Y–3M&nbsp;
            <span className="font-mono">{yc.spread_10y_3m >= 0 ? '+' : ''}{yc.spread_10y_3m}%</span>
          </div>
        )}
      </div>

      {error && !loading ? (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-card)] border border-[var(--color-negative)] bg-[var(--color-negative-soft)] px-4 py-3 text-sm text-[var(--color-negative)]">
          <span>{error}</span>
          <button type="button" onClick={onRetry} className="btn border border-current bg-transparent px-3 py-1.5 text-xs">重試</button>
        </div>
      ) : loading ? (
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {Array.from({ length: 9 }).map((_, i) => (
            <div key={i} aria-hidden="true" className="h-[88px] animate-pulse rounded-xl border border-[var(--color-rule)] bg-[var(--color-paper-2)]" />
          ))}
        </div>
      ) : (
        <div className="space-y-3">
          {byType('yield').length > 0 && (
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)] mb-2">
                Treasury Yields
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                {byType('yield').map(item => (
                  <MacroCard key={item.symbol} item={item} sparkData={item.sparkline} />
                ))}
              </div>
            </div>
          )}
          {([...byType('commodity'), ...byType('currency'), ...byType('volatility')].length > 0) && (
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-widest text-[var(--text-muted)] mb-2">
                Commodities · FX · Vol
              </p>
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5">
                {[...byType('commodity'), ...byType('currency'), ...byType('volatility')].map(item => (
                  <MacroCard key={item.symbol} item={item} sparkData={item.sparkline} />
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function MacroCard({ item, sparkData }) {
  const pos     = (item.change_pct || 0) >= 0;
  const isYield = item.type === 'yield';
  const isVix   = item.symbol === '^VIX';
  const showGreen = isVix ? !pos : pos;

  const priceStr = isYield
    ? `${Number(item.price).toFixed(3)}%`
    : item.unit?.startsWith('$')
      ? `$${Number(item.price).toLocaleString(undefined, {
          minimumFractionDigits: item.price > 100 ? 0 : 2,
          maximumFractionDigits: item.price > 100 ? 0 : 2,
        })}`
      : Number(item.price).toFixed(2);

  return (
    <div className="glass rounded-xl px-3.5 pt-3 pb-2">
      <p className="text-[10px] font-medium text-[var(--text-muted)] truncate">{item.label}</p>
      <p className="mt-1.5 text-lg font-bold font-mono tabular-nums leading-none">{priceStr}</p>
      <div className="mt-1 flex items-center justify-between">
        <span className={`text-xs font-semibold ${showGreen ? 'text-[var(--accent-success)]' : 'text-[var(--accent-danger)]'}`}>
          {pos ? '▲' : '▼'} {Math.abs(item.change_pct).toFixed(2)}%
        </span>
        {item.change_1m_pct != null && (
          <span className="text-[10px] text-[var(--text-muted)]">
            1M {item.change_1m_pct >= 0 ? '+' : ''}{item.change_1m_pct.toFixed(1)}%
          </span>
        )}
      </div>
      <div className="-mx-2 mt-2 overflow-hidden rounded-b-xl">
        <Sparkline data={sparkData} positive={showGreen} height={52} label={`${item.label} 近期走勢`} />
      </div>
    </div>
  );
}

// ── Utilities ─────────────────────────────────────────────────────────────────

function fmtPct(value) {
  if (value == null || Number.isNaN(Number(value))) return 'N/A';
  const n = Number(value);
  return `${n > 0 ? '+' : ''}${n.toFixed(2)}%`;
}

function formatPrice(item) {
  if (item.price == null) return 'N/A';
  const digits = item.symbol?.includes('BTC') || item.symbol?.includes('ETH') ? 0 : 2;
  const prefix = item.asset_type === 'Index' || item.asset_type === 'Volatility' ? '' : '$';
  return `${prefix}${Number(item.price).toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`;
}

function formatFetchedAt(value) {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
