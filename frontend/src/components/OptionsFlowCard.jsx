// 選擇權大單：結論 + 大單卡片 + 隔日 OI 確認。個股選擇權頁與 /options-flow 共用。
// 資料：GET /api/options-flow/ticker/{T} 或 /latest 的一列（src/options_flow.py summarize()）。
import { Link } from 'wouter';
import { fmtMoney } from '../lib/optionsFlow';
import { TrendingUp, TrendingDown, Minus, CheckCircle2, XCircle, HelpCircle } from 'lucide-react';


const fmtInt = (v) => (v == null ? '—' : Number(v).toLocaleString());

// 用盤口位置推的「誰主動、押哪邊」—— 跟 StockWe 那類 app 的「買方看漲／賣方看跌」同一套說法
const SIDE_LABEL = {
  'CALL:buy': '買方看漲',
  'CALL:sell': '賣方看跌',
  'PUT:buy': '買方看跌',
  'PUT:sell': '賣方看漲',
};

const REASON_LABEL = {
  whale: '巨鯨',
  opening: '新倉機率高',
  vol_oi_extreme: '量/OI 極端',
  hedge_like: '像避險',
  stock_replacement: '現股替代',
  leaps: 'LEAPS',
  existing_oi: '可能換倉',
};

const MONEY_LABEL = { ITM: '價內', OTM: '價外', ATM: '價平' };

const STANCE_STYLE = {
  bullish: { color: 'var(--accent-success-text)', bg: 'rgba(16,185,129,0.12)', Icon: TrendingUp },
  bearish: { color: 'var(--accent-danger-text)', bg: 'rgba(239,68,68,0.12)', Icon: TrendingDown },
  mixed: { color: 'var(--accent-amber-text)', bg: 'rgba(245,158,11,0.12)', Icon: Minus },
  neutral: { color: 'var(--text-muted)', bg: 'var(--bg-tertiary)', Icon: Minus },
};

export function StanceBadge({ stance, label }) {
  const st = STANCE_STYLE[stance] || STANCE_STYLE.neutral;
  const { Icon } = st;
  return (
    <span
      className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold whitespace-nowrap"
      style={{ color: st.color, background: st.bg }}
    >
      <Icon size={12} />
      {label}
    </span>
  );
}

function TypePill({ type }) {
  const isCall = type === 'CALL';
  return (
    <span
      className="inline-block rounded px-1.5 py-0.5 text-[11px] font-bold tracking-wide"
      style={{
        color: isCall ? 'var(--accent-success-text)' : 'var(--accent-danger-text)',
        background: isCall ? 'rgba(16,185,129,0.14)' : 'rgba(239,68,68,0.14)',
      }}
    >
      {type}
    </span>
  );
}

function Cell({ label, children, strong }) {
  return (
    <div className="min-w-0">
      <div className="text-[10px] text-[var(--text-muted)] leading-tight">{label}</div>
      <div className={`font-mono text-[13px] leading-snug truncate ${strong ? 'font-bold text-[var(--text-primary)]' : 'text-[var(--text-body)]'}`}>
        {children}
      </div>
    </div>
  );
}

export function FlagCard({ c, showTicker = false }) {
  const sideLabel = SIDE_LABEL[`${c.type}:${c.side}`] || '方向不明';
  const dirColor =
    c.direction === 'bull' ? 'var(--accent-success-text)'
      : c.direction === 'bear' ? 'var(--accent-danger-text)'
        : 'var(--text-muted)';
  return (
    <div className="rounded-xl border border-[var(--glass-border)] bg-[var(--bg-primary)] p-3">
      <div className="flex items-center gap-2 mb-2">
        {showTicker && (
          <Link href={`/stock/${c.ticker}/options`} className="font-bold text-sm text-[var(--accent-cyan-text)] hover:underline">
            {c.ticker}
          </Link>
        )}
        <TypePill type={c.type} />
        <span className="text-xs font-semibold" style={{ color: dirColor }} title="收盤最後一筆成交在 bid–ask 的位置推估">
          {sideLabel}
        </span>
        <span className="text-[10px] text-[var(--text-muted)]">推估</span>
        <span className="ml-auto font-mono text-sm font-bold">{fmtMoney(c.premium)}</span>
      </div>
      <div className="grid grid-cols-4 gap-x-3 gap-y-1.5">
        <Cell label="履約價" strong>${c.strike}</Cell>
        <Cell label="到期日">{c.expiry?.slice(2).replaceAll('-', '/')}</Cell>
        <Cell label="合約數">{fmtInt(c.volume)}</Cell>
        <Cell label="均價(估)">${c.avg_price?.toFixed(2)}</Cell>
        <Cell label="價內外">
          {MONEY_LABEL[c.moneyness] || '—'}
          {c.otm_pct != null && c.moneyness !== 'ATM' && (
            <span className="text-[var(--text-muted)]"> {Math.abs(c.otm_pct).toFixed(0)}%</span>
          )}
        </Cell>
        <Cell label="未平倉">{fmtInt(c.open_interest)}</Cell>
        <Cell label="量/OI">{c.vol_oi == null ? '新' : c.vol_oi.toFixed(1)}</Cell>
        <Cell label="IV">{c.iv ? `${c.iv.toFixed(0)}%` : '—'}</Cell>
      </div>
      {c.reasons?.length > 0 && (
        <div className="flex flex-wrap gap-1 mt-2">
          {c.reasons.map((r) => (
            <span key={r} className="rounded-full bg-[var(--bg-tertiary)] px-2 py-0.5 text-[10px] text-[var(--text-secondary)]">
              {REASON_LABEL[r] || r}
            </span>
          ))}
          <span className="ml-auto text-[10px] text-[var(--text-muted)]">{c.dte} 天到期</span>
        </div>
      )}
    </div>
  );
}

const VERDICT = {
  opened: { label: '新倉確認', Icon: CheckCircle2, color: 'var(--accent-success-text)' },
  closed: { label: '平倉', Icon: XCircle, color: 'var(--accent-danger-text)' },
  unclear: { label: '不明', Icon: HelpCircle, color: 'var(--text-muted)' },
};

export function Confirmations({ rows, date }) {
  if (!rows?.length) return null;
  return (
    <div>
      <h3 className="text-sm font-semibold mb-1">前一交易日大單 · 隔日 OI 結算</h3>
      <p className="text-xs text-[var(--text-muted)] mb-2">
        {date} 的大單，今天的未平倉若增加接近當日量＝真的新建倉（這是整頁可信度最高的資訊）
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-[var(--glass-border)] text-[var(--text-muted)]">
              {['合約', '權利金', '當日量', 'OI 變化', '結果'].map((h) => (
                <th key={h} className="px-2 py-1.5 text-right first:text-left font-medium whitespace-nowrap">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const v = VERDICT[r.verdict] || VERDICT.unclear;
              return (
                <tr key={r.symbol} className="border-b border-[var(--glass-border)]">
                  <td className="px-2 py-1.5 font-mono whitespace-nowrap">{r.label}</td>
                  <td className="px-2 py-1.5 text-right font-mono">{fmtMoney(r.premium)}</td>
                  <td className="px-2 py-1.5 text-right font-mono">{fmtInt(r.volume)}</td>
                  <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                    {fmtInt(r.oi_before)} → {fmtInt(r.oi_after)}
                    <span style={{ color: r.oi_change >= 0 ? 'var(--accent-success-text)' : 'var(--accent-danger-text)' }}>
                      {' '}({r.oi_change >= 0 ? '+' : ''}{fmtInt(r.oi_change)})
                    </span>
                  </td>
                  <td className="px-2 py-1.5 text-right">
                    <span className="inline-flex items-center gap-1 font-semibold" style={{ color: v.color }}>
                      <v.Icon size={12} />{v.label}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Stat({ label, value, sub }) {
  return (
    <div className="rounded-lg bg-[var(--bg-secondary)] px-3 py-2">
      <div className="text-[10px] text-[var(--text-muted)]">{label}</div>
      <div className="font-mono text-sm font-bold">{value}</div>
      {sub && <div className="text-[10px] text-[var(--text-muted)]">{sub}</div>}
    </div>
  );
}

// 個股完整版：insight + 統計 + 大單卡 + 隔日確認
export default function OptionsFlowCard({ data }) {
  if (!data) return null;
  const ins = data.insight || {};
  const flags = data.flags || [];
  const directional = (data.bull_premium || 0) + (data.bear_premium || 0) - (data.hedge_premium || 0);
  const bullPct = directional > 0 ? (data.bull_premium / directional) * 100 : null;

  return (
    <div className="glass rounded-xl overflow-hidden">
      <div className="px-5 py-4 border-b border-[var(--glass-border)] space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold">🐋 選擇權大單</h2>
          <StanceBadge stance={ins.stance} label={ins.stance_zh} />
          <span className="text-xs text-[var(--text-muted)] ml-auto">
            交易日 {data.trade_date} · {data.mode === 'live' ? 'CBOE 延遲 15 分' : '盤後快照'}
          </span>
        </div>
        <p className="text-sm font-medium">{ins.headline}</p>
        {ins.lines?.length > 0 && (
          <ul className="space-y-1 text-[13px] text-[var(--text-body)] list-disc pl-5">
            {ins.lines.map((l, i) => <li key={i}>{l}</li>)}
          </ul>
        )}
      </div>

      <div className="p-5 space-y-5">
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
          <Stat label="到期≥7天 權利金" value={fmtMoney(data.total_premium)}
                sub={`Call ${fmtMoney(data.call_premium)} · Put ${fmtMoney(data.put_premium)}`} />
          <Stat label="Put/Call 量比" value={data.pc_volume_ratio ?? '—'} />
          <Stat label="大單 多 / 空" value={`${fmtMoney(data.bull_premium)} / ${fmtMoney(data.bear_premium)}`}
                sub={bullPct != null ? `多方 ${bullPct.toFixed(0)}%（不含避險）` : null} />
          <Stat label="週內到期（不計）" value={fmtMoney(data.short_dated_premium)} sub="當沖 gamma 為主" />
          <Stat label="深價內（不計）" value={fmtMoney(data.deep_itm_premium)} sub="套利／融資組合" />
        </div>

        {flags.length > 0 ? (
          <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
            {flags.map((c) => <FlagCard key={c.symbol} c={c} />)}
          </div>
        ) : (
          <p className="text-sm text-[var(--text-muted)]">今天沒有符合門檻的大單。</p>
        )}

        <Confirmations rows={data.confirmations} date={data.confirmations_date} />

        <p className="text-[11px] text-[var(--text-muted)] leading-relaxed">
          資料是 CBOE 延遲報價的「每口合約當日累計」，不是逐筆成交：同一口合約一人掃 75,000 口和 300 人各買 250 口看起來一樣。
          買賣方向是收盤最後一筆成交在 bid–ask 的位置推估；門檻：到期 ≥7 天、權利金 ≥$500K 且量/OI ≥0.5（≥$5M 不論量/OI）。
        </p>
      </div>
    </div>
  );
}
