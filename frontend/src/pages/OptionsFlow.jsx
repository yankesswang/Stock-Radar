// 選擇權大單雷達：持倉＋觀察名單＋Mimi＋權值股的盤後大單排行。
// 資料：GET /api/options-flow/latest（src/options_flow.py 每天台北 05:15 掃的快照）
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'wouter';
import axios from '../lib/apiClient';
import { Loader2, RefreshCw, ChevronDown, ChevronRight, CheckCircle2, XCircle } from 'lucide-react';
import { FlagCard, StanceBadge } from '../components/OptionsFlowCard';
import { fmtMoney } from '../lib/optionsFlow';

const SOURCES = [
  { key: 'all', label: '全部' },
  { key: 'holding', label: '持倉' },
  { key: 'watchlist', label: '觀察清單' },
  { key: 'mimi', label: 'Mimi' },
  { key: 'core', label: '權值股' },
];
const SOURCE_LABEL = { holding: '持倉', watchlist: '觀察', mimi: 'Mimi', core: '權值' };

function TickerRow({ r }) {
  const [open, setOpen] = useState(false);
  const ins = r.insight || {};
  const directional = (r.bull_premium || 0) + (r.bear_premium || 0) - (r.hedge_premium || 0);
  const bullPct = directional > 0 ? (r.bull_premium / directional) * 100 : null;
  const cc = r.confirm_counts || {};
  return (
    <>
      <tr
        onClick={() => setOpen((v) => !v)}
        className="border-b border-[var(--glass-border)] cursor-pointer hover:bg-[var(--bg-hover)]"
      >
        <td className="px-3 py-2.5 whitespace-nowrap">
          <span className="inline-flex items-center gap-1.5">
            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            <span className="font-bold">{r.ticker}</span>
            <span className="text-[10px] text-[var(--text-muted)]">{SOURCE_LABEL[r.source] || ''}</span>
          </span>
        </td>
        <td className="px-3 py-2.5"><StanceBadge stance={ins.stance} label={ins.stance_zh} /></td>
        <td className="px-3 py-2.5 text-right font-mono font-semibold">{fmtMoney(r.flagged_premium)}</td>
        <td className="px-3 py-2.5 text-right font-mono hidden sm:table-cell">
          {bullPct != null ? `${bullPct.toFixed(0)}%` : '—'}
        </td>
        <td className="px-3 py-2.5 text-right font-mono hidden md:table-cell">{r.pc_volume_ratio ?? '—'}</td>
        <td className="px-3 py-2.5 text-right hidden md:table-cell whitespace-nowrap text-xs">
          {cc.opened > 0 && (
            <span className="inline-flex items-center gap-0.5 text-[var(--accent-success-text)] mr-2">
              <CheckCircle2 size={12} />{cc.opened}
            </span>
          )}
          {cc.closed > 0 && (
            <span className="inline-flex items-center gap-0.5 text-[var(--accent-danger-text)]">
              <XCircle size={12} />{cc.closed}
            </span>
          )}
          {!cc.opened && !cc.closed && <span className="text-[var(--text-muted)]">—</span>}
        </td>
        <td className="px-3 py-2.5 text-xs text-[var(--text-secondary)] hidden lg:table-cell max-w-[28rem] truncate">
          {ins.lines?.[0] || ''}
        </td>
      </tr>
      {open && (
        <tr className="border-b border-[var(--glass-border)] bg-[var(--bg-secondary)]">
          <td colSpan={7} className="px-4 py-4 space-y-3">
            <p className="text-sm font-medium">{ins.headline}</p>
            {ins.lines?.length > 0 && (
              <ul className="list-disc pl-5 space-y-1 text-[13px] text-[var(--text-body)]">
                {ins.lines.map((l, i) => <li key={i}>{l}</li>)}
              </ul>
            )}
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
              {(r.flags || []).map((c) => <FlagCard key={c.symbol} c={c} />)}
            </div>
            <Link href={`/stock/${r.ticker}/options`} className="inline-block text-xs text-[var(--accent-cyan-text)] hover:underline">
              看 {r.ticker} 全部 {r.n_flags} 筆大單與隔日 OI 確認 →
            </Link>
          </td>
        </tr>
      )}
    </>
  );
}

export default function OptionsFlow() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [source, setSource] = useState('all');
  const [scanMsg, setScanMsg] = useState('');

  const load = () => {
    setLoading(true);
    axios.get('/api/options-flow/latest', { params: { flags: 6 } })
      .then((r) => setData(r.data))
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);

  const rows = useMemo(
    () => (data?.tickers || []).filter((r) => source === 'all' || r.source === source),
    [data, source],
  );
  const whales = useMemo(
    () => (data?.whales || []).filter((c) => source === 'all' || c.source === source).slice(0, 12),
    [data, source],
  );

  const runScan = () => {
    setScanMsg('掃描中…');
    axios.post('/api/options-flow/scan', null, { params: { force: true } })
      .then((r) => setScanMsg(r.data.message))
      .catch((e) => setScanMsg(e?.response?.data?.detail || '掃描啟動失敗'));
  };

  return (
    <div className="container py-6 lg:py-8 space-y-6">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <h1 className="text-xl font-bold">🐋 選擇權大單雷達</h1>
          <p className="text-xs text-[var(--text-muted)] mt-1">
            {data?.trade_date
              ? `交易日 ${data.trade_date} · 掃描 ${data.covered}/${data.universe_size} 檔 · ${data.generated_at?.replace('T', ' ').slice(0, 16)} 產生`
              : '尚無快照'}
            {' · '}每天台北 05:15 自動掃描
          </p>
        </div>
        <div className="ml-auto flex items-center gap-2">
          {scanMsg && <span className="text-xs text-[var(--text-muted)]">{scanMsg}</span>}
          <button
            onClick={runScan}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--glass-border)] px-3 py-1.5 text-xs hover:bg-[var(--bg-hover)]"
            title="重掃整個 universe（約 4–5 分鐘），覆寫同交易日的快照"
          >
            <RefreshCw size={13} /> 重新掃描
          </button>
          <button
            onClick={load}
            className="rounded-lg border border-[var(--glass-border)] px-3 py-1.5 text-xs hover:bg-[var(--bg-hover)]"
          >
            重新載入
          </button>
        </div>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {SOURCES.map((s) => (
          <button
            key={s.key}
            onClick={() => setSource(s.key)}
            className={`rounded-full px-3 py-1 text-xs border transition-colors ${
              source === s.key
                ? 'border-[var(--accent-cyan)] text-[var(--accent-cyan-text)] bg-[var(--bg-tertiary)]'
                : 'border-[var(--glass-border)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]'
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="glass rounded-xl p-16 flex items-center justify-center gap-3 text-[var(--text-muted)]">
          <Loader2 size={18} className="animate-spin" /> <span className="text-sm">載入中…</span>
        </div>
      ) : !data?.trade_date ? (
        <div className="glass rounded-xl p-12 text-center text-sm text-[var(--text-muted)]">
          還沒有快照。按「重新掃描」或等台北 05:15 的排程。
        </div>
      ) : (
        <>
          <div className="glass rounded-xl overflow-hidden">
            <div className="px-5 py-3 border-b border-[var(--glass-border)]">
              <h2 className="text-sm font-semibold">各檔大單排行</h2>
              <p className="text-xs text-[var(--text-muted)] mt-0.5">
                依大單權利金排序 · 多方% 不含避險型 put · ✓／✗＝前一交易日大單隔日 OI 新倉確認／平倉 · 點列展開
              </p>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-[var(--glass-border)] text-xs text-[var(--text-muted)]">
                    <th className="px-3 py-2 text-left font-medium">代號</th>
                    <th className="px-3 py-2 text-left font-medium">立場</th>
                    <th className="px-3 py-2 text-right font-medium">大單權利金</th>
                    <th className="px-3 py-2 text-right font-medium hidden sm:table-cell">多方%</th>
                    <th className="px-3 py-2 text-right font-medium hidden md:table-cell">P/C 量比</th>
                    <th className="px-3 py-2 text-right font-medium hidden md:table-cell">隔日確認</th>
                    <th className="px-3 py-2 text-left font-medium hidden lg:table-cell">重點</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => <TickerRow key={r.ticker} r={r} />)}
                  {rows.length === 0 && (
                    <tr><td colSpan={7} className="px-4 py-8 text-center text-sm text-[var(--text-muted)]">這個分類今天沒有大單</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {whales.length > 0 && (
            <div className="space-y-3">
              <h2 className="text-sm font-semibold">單口合約權利金最大</h2>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
                {whales.map((c) => <FlagCard key={c.symbol} c={c} showTicker />)}
              </div>
            </div>
          )}

          <p className="text-[11px] text-[var(--text-muted)] leading-relaxed">
            CBOE 延遲報價的每口合約當日累計（非逐筆）。買賣方向是收盤成交位置推估；週內到期與深價內（套利／融資組合）不計入大單。
            {data.missing?.length > 0 && ` 沒有選擇權資料：${data.missing.join('、')}。`}
          </p>
        </>
      )}
    </div>
  );
}
