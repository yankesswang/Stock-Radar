// 作者績效：Mimi／FOMO SOC 的建議帳本 + 紀律回測。
// 資料：GET /api/author-recs/report（盤後管線「🧭 作者訊號」階段產出）
//      GET /api/author-recs/portfolio（調參數重算，只讀股價快取）
//      GET /api/author-recs/recs（建議明細）
// 帳戶模擬對「同一天誰先成交」很敏感，所以數字一律附 p10–p90 區間（30 種排序），
// 曲線畫的是報酬落在中位數的那一次。
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'wouter';
import axios from '../lib/apiClient';
import { Loader2, RefreshCw, ExternalLink } from 'lucide-react';
import {
  ResponsiveContainer, LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ReferenceLine,
} from 'recharts';
import { CHART_GRID, CHART_AXIS, CHART_REFERENCE, chartTooltipStyle, chartTooltipLabelStyle } from '../components/chartTheme';

const SOURCES = [
  { key: 'MimiVsJames', label: 'Mimi' },
  { key: 'FOMO SOC', label: 'FOMO SOC' },
  { key: 'TradingAgents', label: 'TradingAgents' },
];
const HZ = { short: '短線', swing: '波段', long: '長線' };
const ACT = {
  buy: ['買進', 'up'], add: ['加碼', 'up'], hold: ['續抱', 'up'], reduce: ['減碼', 'down'],
  sell: ['出場', 'down'], avoid: ['迴避', 'down'], short: ['放空', 'down'], watch: ['觀察', 'flat'],
};
const WHY = { stop: '停損', target: '停利', time: '時間到', open: '持有中', no_fill: '未成交', pending: '等進場', no_price: '無股價' };
const STOP_SRC = { author_price: '作者價', author_pct: '作者 %', author_ma: '作者均線', default: '紀律', none: '—' };

const pct = (v, d = 1) => (v == null ? '—' : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(d)}%`);
const num = (v) => (v == null ? '—' : v >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 0 }) : v.toFixed(2));
const tone = (v) => (v == null ? 'var(--text-muted)' : v >= 0 ? 'var(--accent-success-text)' : 'var(--accent-danger-text)');

function Kpi({ label, value, sub, color }) {
  return (
    <div className="card card-flat p-3 min-w-0">
      <div className="text-[11px] text-[var(--text-meta)]">{label}</div>
      <div className="text-xl font-bold font-mono mt-0.5" style={{ color: color || 'var(--text-primary)' }}>{value}</div>
      {sub && <div className="text-[11px] text-[var(--text-muted)] mt-0.5">{sub}</div>}
    </div>
  );
}

function Chip({ active, onClick, children, title }) {
  return (
    <button
      type="button" onClick={onClick} title={title} aria-pressed={active}
      className="px-2.5 py-1 rounded-md text-xs font-semibold border transition-colors"
      style={{
        borderColor: active ? 'var(--accent-cyan)' : 'var(--glass-border)',
        color: active ? 'var(--accent-cyan-text)' : 'var(--text-secondary)',
        background: active ? 'color-mix(in srgb, var(--accent-cyan) 10%, transparent)' : 'transparent',
      }}
    >
      {children}
    </button>
  );
}

function ActionBadge({ action }) {
  const [label, dir] = ACT[action] || [action, 'flat'];
  const c = dir === 'up' ? 'var(--accent-success-text)' : dir === 'down' ? 'var(--accent-danger-text)' : 'var(--text-secondary)';
  return (
    <span className="inline-block px-1.5 py-0.5 rounded text-[11px] font-semibold border"
      style={{ color: c, borderColor: `color-mix(in srgb, ${c} 35%, transparent)` }}>
      {label}
    </span>
  );
}

function Band({ band, k = 'ret' }) {
  const b = band?.[k];
  if (!b) return null;
  return <>30 種排序 p10–p90：{pct(b.p10, 0)} ～ {pct(b.p90, 0)}</>;
}

function EquityChart({ base, custom }) {
  const data = useMemo(() => {
    const m = new Map();
    (base?.curve || []).forEach((p) => m.set(p.d, { d: p.d, base: p.v, spy: p.spy }));
    (custom?.curve || []).forEach((p) => m.set(p.d, { ...(m.get(p.d) || { d: p.d, spy: p.spy }), custom: p.v }));
    return [...m.values()].sort((a, b) => a.d.localeCompare(b.d));
  }, [base, custom]);
  if (!data.length) return null;
  return (
    <ResponsiveContainer width="100%" height={280}>
      <LineChart data={data} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
        <CartesianGrid stroke={CHART_GRID} strokeDasharray="3 3" vertical={false} />
        <XAxis dataKey="d" tickFormatter={(d) => d.slice(5)} minTickGap={40}
          tick={{ fill: 'var(--text-secondary)', fontSize: 11 }} axisLine={{ stroke: CHART_AXIS }} tickLine={false} />
        <YAxis domain={['auto', 'auto']} tickFormatter={(v) => `${(v - 100).toFixed(0)}%`}
          tick={{ fill: 'var(--text-secondary)', fontSize: 11 }} axisLine={false} tickLine={false} width={44} />
        <ReferenceLine y={100} stroke={CHART_REFERENCE} strokeDasharray="3 3" />
        <Tooltip contentStyle={chartTooltipStyle} labelStyle={chartTooltipLabelStyle}
          formatter={(v, n) => [`${(v - 100).toFixed(1)}%`, n]} />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <Line dataKey="base" name="預設紀律" stroke="#0052ff" strokeWidth={2} dot={false} isAnimationActive={false} />
        {custom && <Line dataKey="custom" name="自訂參數" stroke="#d97706" strokeWidth={2} dot={false} isAnimationActive={false} />}
        <Line dataKey="spy" name="SPY" stroke="#64748b" strokeWidth={1.5} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  );
}

const STOP_OPTS = [{ v: 5, l: '-5%' }, { v: 8, l: '-8%' }, { v: 10, l: '-10%' }, { v: 15, l: '-15%' }, { v: 0, l: '不停損' }];
const SIZE_OPTS = [{ a: 0.05, s: 20, l: '5%×20 檔' }, { a: 0.1, s: 10, l: '10%×10 檔' }, { a: 0.03, s: 33, l: '3%×33 檔' }];

function Controls({ p, set }) {
  const toggleHz = (h) => {
    const s = new Set(p.horizons);
    if (s.has(h)) s.delete(h); else s.add(h);
    if (s.size) set({ ...p, horizons: [...s] });
  };
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
      <div className="flex items-center gap-1.5"><span className="text-[var(--text-meta)]">類型</span>
        {Object.entries(HZ).map(([k, l]) => <Chip key={k} active={p.horizons.includes(k)} onClick={() => toggleHz(k)}>{l}</Chip>)}
      </div>
      <div className="flex items-center gap-1.5"><span className="text-[var(--text-meta)]">停損</span>
        {STOP_OPTS.map((o) => <Chip key={o.v} active={p.stop === o.v} onClick={() => set({ ...p, stop: o.v })}>{o.l}</Chip>)}
      </div>
      <div className="flex items-center gap-1.5"><span className="text-[var(--text-meta)]">判定</span>
        <Chip active={p.mode === 'intraday'} onClick={() => set({ ...p, mode: 'intraday' })} title="盤中碰到就出場（回測較佳）">盤中</Chip>
        <Chip active={p.mode === 'close'} onClick={() => set({ ...p, mode: 'close' })} title="收盤跌破才出場">收盤</Chip>
      </div>
      <div className="flex items-center gap-1.5"><span className="text-[var(--text-meta)]">部位</span>
        {SIZE_OPTS.map((o) => <Chip key={o.l} active={p.alloc === o.a} onClick={() => set({ ...p, alloc: o.a, slots: o.s })}>{o.l}</Chip>)}
      </div>
      <div className="flex items-center gap-1.5"><span className="text-[var(--text-meta)]">最長持有</span>
        {[10, 20, 40].map((d) => <Chip key={d} active={p.hold === d} onClick={() => set({ ...p, hold: d })}>{d} 天</Chip>)}
      </div>
    </div>
  );
}

function Scorecard({ sc }) {
  const rows = [['long', '看多（買進／加碼／續抱）'], ['short', '看空／迴避（反向計分）']];
  const hs = [['5', '5 日'], ['20', '20 日'], ['60', '60 日'], ['now', '抱到今天']];
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead><tr className="text-[var(--text-meta)]">
          <th className="text-left py-1.5 pr-3 font-medium">相對 SPY 超額</th>
          {hs.map(([, l]) => <th key={l} className="text-right py-1.5 px-2 font-medium">{l}</th>)}
        </tr></thead>
        <tbody>
          {rows.map(([k, label]) => (
            <tr key={k} className="border-t border-[var(--glass-border)]">
              <td className="py-2 pr-3">{label}</td>
              {hs.map(([h]) => {
                const c = sc?.[k]?.[h] || {};
                return (
                  <td key={h} className="py-2 px-2 text-right font-mono whitespace-nowrap">
                    <span style={{ color: tone(c.avg) }}>{pct(c.avg)}</span>
                    <span className="text-[var(--text-muted)]"> · 中位 {pct(c.median)} · 勝率 {c.hit == null ? '—' : `${(c.hit * 100).toFixed(0)}%`}</span>
                    <div className="text-[10px] text-[var(--text-muted)]">n={c.n ?? 0}</div>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OpenTable({ rows }) {
  if (!rows?.length) return <p className="text-xs text-[var(--text-muted)] py-3">目前沒有持有中的訊號。</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead><tr className="text-[var(--text-meta)] text-left">
          <th className="py-1.5 pr-2 font-medium">代號</th><th className="py-1.5 px-2 font-medium">訊號日</th>
          <th className="py-1.5 px-2 font-medium text-right">進場</th><th className="py-1.5 px-2 font-medium text-right">現價</th>
          <th className="py-1.5 px-2 font-medium text-right">損益</th><th className="py-1.5 px-2 font-medium text-right">停損</th>
          <th className="py-1.5 px-2 font-medium text-right">距停損</th><th className="py-1.5 px-2 font-medium text-right">目標</th>
          <th className="py-1.5 px-2 font-medium hidden lg:table-cell">原文</th>
        </tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.rec_id} className="border-t border-[var(--glass-border)]">
              <td className="py-2 pr-2 font-bold"><Link href={`/stock/${r.ticker}`} className="hover:underline">{r.ticker}</Link>
                <span className="ml-1 text-[10px] text-[var(--text-muted)]">{HZ[r.horizon] || ''}</span></td>
              <td className="py-2 px-2 font-mono">{r.date?.slice(5)}</td>
              <td className="py-2 px-2 text-right font-mono">{num(r.entry)}</td>
              <td className="py-2 px-2 text-right font-mono">{num(r.price_now)}</td>
              <td className="py-2 px-2 text-right font-mono" style={{ color: tone(r.ret) }}>{pct(r.ret)}</td>
              <td className="py-2 px-2 text-right font-mono">{num(r.stop)}<span className="ml-1 text-[10px] text-[var(--text-muted)]">{STOP_SRC[r.stop_type]}</span></td>
              <td className="py-2 px-2 text-right font-mono" style={{ color: r.dist_to_stop != null && r.dist_to_stop < 0.03 ? 'var(--accent-danger-text)' : undefined }}>{pct(r.dist_to_stop)}</td>
              <td className="py-2 px-2 text-right font-mono">{num(r.target)}</td>
              <td className="py-2 px-2 text-[var(--text-secondary)] hidden lg:table-cell max-w-[22rem] truncate" title={r.quote}>{r.quote}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const ACTION_GROUPS = [
  { k: '', l: '全部' }, { k: 'buy,add', l: '買進類' }, { k: 'hold', l: '續抱' },
  { k: 'reduce,sell', l: '減碼／出場' }, { k: 'avoid,short', l: '迴避／放空' }, { k: 'watch', l: '觀察' },
];

function RecsTable({ source }) {
  const [act, setAct] = useState('buy,add');
  const [hz, setHz] = useState('');
  const [month, setMonth] = useState('');
  const [data, setData] = useState(null);
  const [limit, setLimit] = useState(60);
  useEffect(() => {
    axios.get('/api/author-recs/recs', { params: { source, action: act, horizon: hz, month, limit } })
      .then((r) => setData(r.data)).catch(() => setData(null));
  }, [source, act, hz, month, limit]);
  const months = useMemo(() => {
    const out = [];
    for (let m = 1; m <= 12; m += 1) out.push(`2026-${String(m).padStart(2, '0')}`);
    return out;
  }, []);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1.5 items-center text-xs">
        {ACTION_GROUPS.map((g) => <Chip key={g.l} active={act === g.k} onClick={() => setAct(g.k)}>{g.l}</Chip>)}
        <span className="mx-1 text-[var(--text-muted)]">｜</span>
        <Chip active={hz === ''} onClick={() => setHz('')}>全部期間</Chip>
        {Object.entries(HZ).map(([k, l]) => <Chip key={k} active={hz === k} onClick={() => setHz(k)}>{l}</Chip>)}
        <select value={month} onChange={(e) => setMonth(e.target.value)}
          className="ml-1 rounded-md border border-[var(--glass-border)] bg-[var(--field-bg)] px-2 py-1 text-xs">
          <option value="">全年</option>
          {months.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
        <span className="text-[var(--text-muted)] ml-auto">{data ? `${data.total} 則` : ''}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-xs">
          <thead><tr className="text-[var(--text-meta)] text-left">
            <th className="py-1.5 pr-2 font-medium">日期</th><th className="py-1.5 px-2 font-medium">代號</th>
            <th className="py-1.5 px-2 font-medium">動作</th><th className="py-1.5 px-2 font-medium text-right">進場／停損／目標</th>
            <th className="py-1.5 px-2 font-medium text-right">20 日超額</th><th className="py-1.5 px-2 font-medium text-right">60 日超額</th>
            <th className="py-1.5 px-2 font-medium text-right">至今</th><th className="py-1.5 px-2 font-medium">紀律結果</th>
            <th className="py-1.5 px-2 font-medium hidden lg:table-cell">原文</th>
          </tr></thead>
          <tbody>
            {(data?.recs || []).map((r) => {
              const sign = ACT[r.action]?.[1] === 'down' ? -1 : 1;
              const t = r.trade;
              return (
                <tr key={r.id} className="border-t border-[var(--glass-border)] align-top">
                  <td className="py-2 pr-2 font-mono whitespace-nowrap">{r.date.slice(5)}</td>
                  <td className="py-2 px-2 font-bold whitespace-nowrap"><Link href={`/stock/${r.ticker}`} className="hover:underline">{r.ticker}</Link></td>
                  <td className="py-2 px-2 whitespace-nowrap"><ActionBadge action={r.action} />
                    {r.horizon && <span className="ml-1 text-[10px] text-[var(--text-muted)]">{HZ[r.horizon]}</span>}</td>
                  <td className="py-2 px-2 text-right font-mono whitespace-nowrap text-[var(--text-secondary)]">
                    {r.entry_low || r.entry_high ? `${num(r.entry_low)}${r.entry_high && r.entry_high !== r.entry_low ? `–${num(r.entry_high)}` : ''}` : '市價'}
                    {' / '}{r.stop_price ? num(r.stop_price) : r.stop_pct ? `-${r.stop_pct}%` : r.stop_ma || '—'}
                    {' / '}{num(r.target)}
                  </td>
                  <td className="py-2 px-2 text-right font-mono" style={{ color: tone(r.x20 == null ? null : sign * r.x20) }}>{pct(r.x20)}</td>
                  <td className="py-2 px-2 text-right font-mono" style={{ color: tone(r.x60 == null ? null : sign * r.x60) }}>{pct(r.x60)}</td>
                  <td className="py-2 px-2 text-right font-mono">{pct(r.r_now)}</td>
                  <td className="py-2 px-2 whitespace-nowrap">
                    {t?.ret != null
                      ? <span style={{ color: tone(t.ret) }}>{WHY[t.why] || t.why} {pct(t.ret)}</span>
                      : <span className="text-[var(--text-muted)]">{t ? (WHY[t.why] || t.why) : ''}</span>}
                  </td>
                  <td className="py-2 px-2 text-[var(--text-secondary)] hidden lg:table-cell max-w-[26rem]">
                    <span className="line-clamp-2" title={r.title}>{r.quote}</span>
                    {r.url && <a href={r.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-0.5 text-[var(--accent-cyan-text)] text-[10px]">原文 <ExternalLink size={10} /></a>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {data && data.total > (data.recs?.length || 0) && (
        <button type="button" className="btn btn-ghost text-xs w-full" onClick={() => setLimit((n) => n + 100)}>
          再載入 100 則（{data.recs.length}／{data.total}）
        </button>
      )}
    </div>
  );
}

const DEFAULT_P = { horizons: ['short', 'swing'], stop: 8, mode: 'intraday', alloc: 0.05, slots: 20, hold: 20 };
const isDefault = (p) => JSON.stringify({ ...p, horizons: [...p.horizons].sort() })
  === JSON.stringify({ ...DEFAULT_P, horizons: [...DEFAULT_P.horizons].sort() });

export default function AuthorScorecard() {
  const [rep, setRep] = useState(null);
  const [err, setErr] = useState('');
  const [src, setSrc] = useState('MimiVsJames');
  const [p, setP] = useState(DEFAULT_P);
  const [custom, setCustom] = useState(null);
  const [msg, setMsg] = useState('');

  const load = () => axios.get('/api/author-recs/report')
    .then((r) => { setRep(r.data); setErr(''); })
    .catch((e) => setErr(e?.response?.data?.detail || e?.response?.data?.error?.message || '讀取失敗'));
  useEffect(() => { load(); }, []);

  useEffect(() => {
    if (isDefault(p)) return undefined;
    let alive = true;
    axios.get('/api/author-recs/portfolio', {
      params: {
        source: src, horizons: p.horizons.join(','), stop_pct: p.stop || 8, use_stop: p.stop > 0,
        stop_mode: p.mode, alloc: p.alloc, slots: p.slots, max_hold: p.hold,
      },
    }).then((r) => { if (alive) setCustom({ key: JSON.stringify([p, src]), data: r.data.sources?.[src] || null }); })
      .catch(() => { if (alive) setCustom({ key: JSON.stringify([p, src]), data: null }); });
    return () => { alive = false; };
  }, [p, src]);

  const refresh = () => {
    setMsg('重算中…（抓股價約 1 分鐘）');
    axios.post('/api/author-recs/refresh').then(() => setTimeout(() => { load(); setMsg(''); }, 60000))
      .catch(() => setMsg('觸發失敗'));
  };

  if (err) return <div className="container py-8 text-sm text-[var(--text-secondary)]">{err}</div>;
  if (!rep) return <div className="container py-8 flex items-center gap-2 text-sm text-[var(--text-muted)]"><Loader2 size={16} className="animate-spin" /> 載入中…</div>;

  const s = rep.sources?.[src] || {};
  const pf = s.portfolio || {};
  const ns = s.portfolio_no_stop || {};
  const tr = s.trades?.discipline || {};
  const want = isDefault(p) ? null : JSON.stringify([p, src]);
  const busy = want != null && custom?.key !== want;
  const cpf = want != null && custom?.key === want ? custom.data?.portfolio : null;
  const spy = rep.benchmarks?.SPY;

  return (
    <div className="container py-6 lg:py-8 space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <h1 className="text-xl font-bold">🧭 作者績效</h1>
          <p className="text-xs text-[var(--text-muted)] mt-1">
            財經 digest 筆記抽出的操作建議，照紀律回測。資料至 {rep.as_of}｜更新 {rep.generated_at?.replace('T', ' ').slice(0, 16)}
          </p>
        </div>
        <div className="ml-auto flex items-center gap-2">
          {msg && <span className="text-xs text-[var(--text-muted)]">{msg}</span>}
          <button type="button" className="btn btn-ghost text-xs" onClick={refresh}><RefreshCw size={14} /> 重算</button>
        </div>
      </div>

      <div className="flex gap-2">
        {SOURCES.map((x) => (
          <Chip key={x.key} active={src === x.key} onClick={() => setSrc(x.key)}>
            {x.label} <span className="font-normal opacity-70">{rep.sources?.[x.key]?.notes ?? 0} {x.key === 'TradingAgents' ? '次' : '篇'}</span>
          </Chip>
        ))}
      </div>

      <section className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
        <Kpi label="今年報酬（預設紀律）" value={pct(pf.ret)} color={tone(pf.ret)} sub={<Band band={pf.band} />} />
        <Kpi label="年化" value={pct(pf.cagr)} color={tone(pf.cagr)} sub={`SPY 今年 ${pct(spy)}`} />
        <Kpi label="最大回撤" value={pct(pf.max_dd)} color="var(--accent-danger-text)" sub={`不停損：${pct(ns.max_dd)}`} />
        <Kpi label="Sharpe" value={pf.sharpe == null ? '—' : pf.sharpe.toFixed(2)} sub={`不停損：${ns.sharpe == null ? '—' : ns.sharpe.toFixed(2)}`} />
        <Kpi label="不停損對照" value={pct(ns.ret)} color={tone(ns.ret)} sub={<Band band={ns.band} />} />
        <Kpi label="逐筆勝率" value={tr.win_rate == null ? '—' : `${(tr.win_rate * 100).toFixed(0)}%`}
          sub={`${tr.n || 0} 筆｜平均 ${pct(tr.avg)}｜停損率 ${tr.stop_rate == null ? '—' : `${(tr.stop_rate * 100).toFixed(0)}%`}`} />
      </section>

      <section className="card card-flat p-4 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold">帳戶模擬（$100k 起，訊號依序成交、滿倉跳過、同檔不重複）</h2>
          {busy && <Loader2 size={14} className="animate-spin text-[var(--text-muted)]" />}
          {cpf && (
            <span className="text-xs ml-auto">
              自訂參數：<b style={{ color: tone(cpf.ret) }}>{pct(cpf.ret)}</b>
              <span className="text-[var(--text-muted)]">（<Band band={cpf.band} />）｜回撤 {pct(cpf.max_dd)}｜Sharpe {cpf.sharpe?.toFixed(2) ?? '—'}｜成交 {cpf.taken}/{cpf.signals}</span>
            </span>
          )}
        </div>
        <Controls p={p} set={setP} />
        <EquityChart base={pf} custom={cpf} />
        <p className="text-[11px] text-[var(--text-muted)]">
          預設紀律：短線＋波段、盤中 -8%（作者有寫停損就用作者的）、每筆 5% 最多 20 檔、最長 20 個交易日、碰目標停利。
          同一天的訊號誰先成交是運氣，所以報酬附 30 種排序的 p10–p90；曲線是中位數那一次。未計手續費與現金利息。
        </p>
      </section>

      <section className="card card-flat p-4 space-y-2">
        <h2 className="text-sm font-semibold">持有中（預設紀律）<span className="ml-2 text-xs font-normal text-[var(--text-muted)]">{s.open?.length || 0} 檔</span></h2>
        <OpenTable rows={s.open} />
        {s.recent_exits?.length > 0 && (
          <div className="pt-2 text-xs space-y-1">
            <div className="text-[var(--text-meta)]">近 3 個交易日出場</div>
            {s.recent_exits.map((t) => (
              <div key={t.rec_id}>
                <b>{t.ticker}</b> {WHY[t.why]} {num(t.exit)}（<span style={{ color: tone(t.ret) }}>{pct(t.ret)}</span>）
                <span className="text-[var(--text-muted)]"> {t.d_exit}｜{t.date} 訊號</span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="card card-flat p-4 space-y-2">
        <h2 className="text-sm font-semibold">方向準確度（固定持有期，相對 SPY）</h2>
        <Scorecard sc={s.scorecard} />
        <p className="text-[11px] text-[var(--text-muted)]">看空／迴避類反向計分：說避開的股票跑輸 SPY 才算對。「抱到今天」會吃到整段修正，不代表作者的實際出場。</p>
      </section>

      <section className="card card-flat p-4 space-y-2">
        <h2 className="text-sm font-semibold">建議明細</h2>
        <RecsTable source={src} />
      </section>
    </div>
  );
}
