// 盤中戰情：即時新聞 + 盤勢異常 → 投資經理人 agent 的盤中決策。
// 資料：GET /api/intraday/feed（每 30 秒），邏輯在 src/intraday/。
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'wouter';
import axios from '../lib/apiClient';
import {
  Loader2, Zap, Bell, BellOff, Bot, Play, Send, ExternalLink, CheckCircle2, XCircle, Newspaper, Activity,
} from 'lucide-react';

const ACTION = {
  hold: ['維持', 'neutral'], add: ['加碼', 'bull'], open: ['建倉', 'bull'], trim: ['減碼', 'bear'],
  exit: ['出場', 'bear'], stop_loss: ['停損', 'bear'], hedge: ['避險', 'bear'], watch: ['觀察', 'neutral'],
  avoid: ['不碰', 'bear'],
};
const TONE = {
  bull: { color: 'var(--accent-success-text)', bg: 'rgba(16,185,129,0.12)' },
  bear: { color: 'var(--accent-danger-text)', bg: 'rgba(239,68,68,0.12)' },
  neutral: { color: 'var(--text-secondary)', bg: 'var(--bg-tertiary)' },
};
const URGENCY = { high: ['緊急', 'var(--accent-danger-text)'], medium: ['留意', 'var(--accent-amber-text)'], low: ['參考', 'var(--text-muted)'] };
const SESSION = { pre: '盤前', regular: '盤中', post: '盤後', closed: '休市' };
const KIND = { followup: '後續報導', news: '新聞', move: '異常漲跌', trigger: '晨報觸發', stop: '跌破停損', market: '大盤', cluster: '新聞密集', manual: '手動' };
const PRICED = { yes: '大致反映', partly: '部分反映', no: '尚未反映' };
const VS = { confirm: '延續晨報', revise: '修正晨報', new: '新判斷' };

const pct = (v, d = 2) => (v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}%`);
const pctColor = (v) => (v == null ? 'var(--text-muted)' : v > 0 ? 'var(--accent-success-text)' : v < 0 ? 'var(--accent-danger-text)' : 'var(--text-secondary)');
const tpe = (iso) => (iso ? new Date(iso).toLocaleString('zh-TW', { timeZone: 'Asia/Taipei', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }) : '—');

function Toggle({ on, onClick, iconOn: On, iconOff: Off, label }) {
  const I = on ? On : Off;
  return (
    <button
      onClick={onClick}
      className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--glass-border)] px-2.5 py-1.5 text-xs hover:bg-[var(--bg-hover)]"
      style={{ color: on ? 'var(--accent-success-text)' : 'var(--text-muted)' }}
    >
      <I size={13} /> {label}{on ? '開' : '關'}
    </button>
  );
}

function DecisionCard({ d }) {
  const [label, tone] = ACTION[d.action] || [d.action, 'neutral'];
  const st = TONE[tone];
  const [ul, uc] = URGENCY[d.urgency] || URGENCY.medium;
  const b = d.body || {};
  return (
    <div className="glass rounded-xl p-4 space-y-2.5">
      <div className="flex flex-wrap items-center gap-2">
        {d.ticker === 'MARKET'
          ? <span className="font-bold">整體部位</span>
          : <Link href={`/stock/${d.ticker}`} className="font-bold hover:underline">{d.ticker}</Link>}
        <span className="rounded-full px-2 py-0.5 text-xs font-bold" style={{ color: st.color, background: st.bg }}>{label}</span>
        <span className="text-xs font-semibold" style={{ color: uc }}>{ul}</span>
        {b.edge && (
          <span className="rounded px-1.5 py-0.5 text-[11px] font-semibold"
                style={{ background: 'var(--bg-tertiary)', color: b.edge === 'strong' ? 'var(--accent-success-text)' : b.edge === 'weak' ? 'var(--accent-amber-text)' : 'var(--text-muted)' }}>
            edge {{ none: '無', weak: '弱', strong: '強' }[b.edge] || b.edge}
          </span>
        )}
        {d.confidence != null && <span className="text-xs text-[var(--text-muted)]">信心 {d.confidence}</span>}
        {b.vs_morning && <span className="text-xs text-[var(--text-muted)]">· {VS[b.vs_morning] || b.vs_morning}</span>}
        <span className="ml-auto text-xs text-[var(--text-muted)]">{tpe(d.created_at)}{d.pushed ? ' · 已推播' : ''}</span>
      </div>
      <p className="text-[15px] font-semibold leading-snug">{d.headline}</p>
      <dl className="grid grid-cols-[4.5rem_1fr] gap-x-2 gap-y-1.5 text-[13px] leading-relaxed">
        {[['發生', b.what_happened], ['第一層', b.first_level?.reaction], ['已定價', b.consensus],
          ['差異觀點', b.variant_view], ['基準率', b.base_rate], ['操作', b.plan], ['錯在哪', b.invalidation]]
          .filter(([, v]) => v)
          .map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-[var(--text-muted)]">{k}</dt>
              <dd className={k === '操作' ? 'font-medium text-[var(--text-primary)]' : 'text-[var(--text-body)]'}>{v}</dd>
            </div>
          ))}
      </dl>
      {Array.isArray(b.scenarios) && b.scenarios.length > 0 && (
        <div className="rounded-lg bg-[var(--bg-secondary)] px-3 py-2 text-xs">
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            {b.scenarios.map((sc, i) => (
              <span key={i}>
                <span className="text-[var(--text-muted)]">{sc.name}</span>{' '}
                <span className="font-mono">{Math.round((sc.prob || 0) * 100)}% · ${sc.price}</span>
                {sc.why && <span className="text-[var(--text-muted)]">（{sc.why}）</span>}
              </span>
            ))}
          </div>
          {b.ev_computed_pct != null && (
            <div className="mt-1 font-semibold" style={{ color: pctColor(b.ev_computed_pct) }}>
              期望值 {pct(b.ev_computed_pct, 1)}
            </div>
          )}
        </div>
      )}
      {b.red_team?.verdict && b.red_team.verdict !== 'skipped' && (
        <div className="rounded-lg border border-[var(--glass-border)] px-3 py-2 text-xs leading-relaxed">
          <span className="font-semibold">🛡️ 反方審查：{{ upheld: '維持', modified: '修改', overturned: '推翻' }[b.red_team.verdict] || b.red_team.verdict}</span>
          {b.draft_action && b.draft_action !== d.action && (
            <span className="text-[var(--text-muted)]">（草稿：{ACTION[b.draft_action]?.[0] || b.draft_action} → {label}）</span>
          )}
          <div className="text-[var(--text-body)] mt-0.5">{b.red_team.challenge}</div>
          {b.red_team.change && b.red_team.change !== '無' && <div className="text-[var(--text-muted)]">改動：{b.red_team.change}</div>}
        </div>
      )}
      {(b.guard || []).map((g, i) => (
        <div key={i} className="text-xs text-[var(--accent-amber-text)]">程式守門：{g}</div>
      ))}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-1 text-xs text-[var(--text-muted)] border-t border-[var(--glass-border)]">
        {b.priced_in && <span>已定價：{PRICED[b.priced_in] || b.priced_in}</span>}
        {b.stop != null && <span>停損 ${b.stop}</span>}
        {b.trigger_price != null && <span>觸發 ${b.trigger_price}{b.direction === 'above' ? ' 漲破' : b.direction === 'below' ? ' 跌破' : ''}</span>}
        {d.price != null && (
          <span>
            決策價 ${d.price}
            {d.since_pct != null && (
              <>
                {' → '}<span style={{ color: pctColor(d.since_pct) }}>{pct(d.since_pct)}</span>
                <span>（扣 SPY {pct(d.since_excess_pct)}）</span>
              </>
            )}
          </span>
        )}
        {d.since_verdict === 'right' && <span className="inline-flex items-center gap-0.5 text-[var(--accent-success-text)]"><CheckCircle2 size={12} />方向對</span>}
        {d.since_verdict === 'wrong' && <span className="inline-flex items-center gap-0.5 text-[var(--accent-danger-text)]"><XCircle size={12} />方向錯</span>}
      </div>
    </div>
  );
}

function AskBox({ onDone }) {
  const [ticker, setTicker] = useState('');
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const submit = (e) => {
    e.preventDefault();
    if (!ticker.trim()) return;
    setBusy(true);
    setMsg('經理人查證中，通常 1–4 分鐘…');
    axios.post('/api/intraday/ask', { ticker: ticker.trim().toUpperCase(), question: q || null }, { timeout: 11 * 60 * 1000 })
      .then((r) => { setMsg(r.data?.agent?.status === 'ok' ? '完成' : `經理人：${r.data?.agent?.status || '無回應'}`); onDone(); })
      .catch((err) => setMsg(err?.response?.data?.detail || '失敗'))
      .finally(() => setBusy(false));
  };
  return (
    <form onSubmit={submit} className="glass rounded-xl p-4 space-y-2">
      <h3 className="text-sm font-semibold flex items-center gap-1.5"><Bot size={14} /> 問經理人</h3>
      <div className="flex gap-2">
        <input
          value={ticker} onChange={(e) => setTicker(e.target.value)} placeholder="代號"
          className="w-24 rounded-lg border border-[var(--glass-border)] bg-[var(--field-bg)] px-2.5 py-1.5 text-sm uppercase"
        />
        <input
          value={q} onChange={(e) => setQ(e.target.value)} placeholder="想問什麼（可留空）"
          className="flex-1 min-w-0 rounded-lg border border-[var(--glass-border)] bg-[var(--field-bg)] px-2.5 py-1.5 text-sm"
        />
        <button disabled={busy} className="inline-flex items-center gap-1 rounded-lg bg-[var(--accent-cyan)] px-3 py-1.5 text-sm text-white disabled:opacity-50">
          {busy ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
        </button>
      </div>
      {msg && <p className="text-xs text-[var(--text-muted)]">{msg}</p>}
    </form>
  );
}

export default function LiveDesk() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [newsHeldOnly, setNewsHeldOnly] = useState(true);

  const load = useCallback(() => {
    axios.get('/api/intraday/feed')
      .then((r) => setData(r.data))
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => {
    load();
    const id = setInterval(load, 30000);
    return () => clearInterval(id);
  }, [load]);

  const st = data?.status;
  const cfg = st?.config || {};
  const setCfg = (patch) => axios.post('/api/intraday/config', patch).then(load);
  const runNow = () => {
    setRunning(true);
    axios.post('/api/intraday/run', null, { timeout: 11 * 60 * 1000 }).finally(() => { setRunning(false); load(); });
  };

  const m = data?.market;
  const held = useMemo(() => new Set((m?.stocks || []).filter((s) => s.held).map((s) => s.ticker)), [m]);
  const news = (data?.news || []).filter((n) => !newsHeldOnly || held.size === 0 || held.has(n.ticker));

  return (
    <div className="container py-6 lg:py-8 space-y-5">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <h1 className="text-xl font-bold flex items-center gap-2"><Zap size={20} /> 盤中戰情</h1>
          <p className="text-xs text-[var(--text-muted)] mt-1">
            {SESSION[st?.session] || '—'}
            {st?.interval_seconds ? ` · 每 ${st.interval_seconds / 60} 分鐘巡一次` : ' · 不巡邏'}
            {' · '}上次 {st?.last_cycle ? tpe(st.last_cycle) : '—'}
            {' · '}今日叫醒經理人 {st?.runs_today ?? 0}/{cfg.max_runs_per_day ?? '—'} 次
            {st?.pending_events ? ` · 待處理事件 ${st.pending_events}` : ''}
          </p>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Toggle on={!!cfg.agent_enabled} onClick={() => setCfg({ agent_enabled: !cfg.agent_enabled })} iconOn={Bot} iconOff={Bot} label="經理人" />
          <Toggle on={!!cfg.push} onClick={() => setCfg({ push: !cfg.push })} iconOn={Bell} iconOff={BellOff} label="推播" />
          <button
            onClick={runNow} disabled={running}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--glass-border)] px-2.5 py-1.5 text-xs hover:bg-[var(--bg-hover)] disabled:opacity-50"
          >
            {running ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />} 立即巡邏
          </button>
        </div>
      </div>

      {m && (
        <div className="glass rounded-xl px-4 py-3 space-y-2">
          <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm">
            {Object.entries(m.ext_indexes || {}).map(([k, v]) => (
              <span key={`ext-${k}`} className="font-mono whitespace-nowrap">
                <span className="text-[var(--accent-amber-text)]">{k} {m.session === 'pre' ? '盤前' : '盤後'}</span>{' '}
                {v.price}{' '}<span style={{ color: pctColor(v.change_pct) }}>{pct(v.change_pct)}</span>
              </span>
            ))}
            {['SPY', 'QQQ', 'IWM', '^VIX', 'TLT', 'UUP'].map((s) => {
              const q = m.indexes?.[s];
              return q ? (
                <span key={s} className="font-mono whitespace-nowrap">
                  <span className="text-[var(--text-muted)]">{s.replace('^', '')}</span>{' '}
                  {q.price}{' '}<span style={{ color: pctColor(q.change_percent) }}>{pct(q.change_percent)}</span>
                </span>
              ) : null;
            })}
          </div>
          <div className="flex flex-wrap gap-1.5">
            {Object.entries(m.sectors || {}).filter(([, v]) => v != null).sort((a, b) => b[1] - a[1]).map(([k, v]) => (
              <span key={k} className="rounded px-1.5 py-0.5 text-[11px] font-mono" style={{ color: pctColor(v), background: 'var(--bg-tertiary)' }}>
                {k} {pct(v, 1)}
              </span>
            ))}
          </div>
        </div>
      )}

      {loading ? (
        <div className="glass rounded-xl p-16 flex justify-center text-[var(--text-muted)]"><Loader2 className="animate-spin" /></div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <div className="lg:col-span-2 space-y-3">
            <h2 className="text-sm font-semibold flex items-center gap-1.5"><Bot size={14} /> 經理人決策（24 小時）</h2>
            {(data?.decisions || []).length === 0 && (
              <div className="glass rounded-xl p-8 text-center text-sm text-[var(--text-muted)]">
                還沒有盤中決策。有重大新聞、異常漲跌、晨報觸發價被穿越或大盤急跌時，經理人會自動上工。
              </div>
            )}
            {(data?.decisions || []).map((d) => <DecisionCard key={d.id} d={d} />)}
            {data?.runs?.filter((r) => r.market_view).slice(0, 1).map((r) => (
              <p key={r.id} className="text-xs text-[var(--text-muted)]">最新盤勢判斷（{tpe(r.started_at)}）：{r.market_view}</p>
            ))}
          </div>

          <div className="space-y-5">
            <AskBox onDone={load} />

            <div className="glass rounded-xl overflow-hidden">
              <h3 className="px-4 py-2.5 text-sm font-semibold border-b border-[var(--glass-border)] flex items-center gap-1.5">
                <Activity size={14} /> 異常監控（依 σ 排序）
              </h3>
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-[var(--text-muted)]">
                    <th className="px-3 py-1.5 text-left font-medium">代號</th>
                    <th className="px-2 py-1.5 text-right font-medium">{m?.session === 'pre' ? '盤前' : m?.session === 'post' ? '盤後' : '當日'}</th>
                    <th className="px-2 py-1.5 text-right font-medium">vs SPY</th>
                    <th className="px-3 py-1.5 text-right font-medium">σ</th>
                  </tr>
                </thead>
                <tbody>
                  {(m?.stocks || []).slice(0, 12).map((s) => {
                    const ext = s.ext_change_pct != null;
                    const chg = ext ? s.ext_change_pct : s.change_pct;
                    const ex = ext ? s.ext_excess_spy : s.excess_spy;
                    const z = ext ? s.ext_z : s.z;
                    return (
                    <tr key={s.ticker} className="border-t border-[var(--glass-border)]">
                      <td className="px-3 py-1.5 whitespace-nowrap">
                        <Link href={`/stock/${s.ticker}`} className="font-semibold hover:underline">{s.ticker}</Link>
                        {s.held && <span className="ml-1 text-[10px] text-[var(--text-muted)]">持</span>}
                        {s.crossings?.length > 0 && <span className="ml-1 text-[10px] text-[var(--accent-danger-text)]">觸發</span>}
                      </td>
                      <td className="px-2 py-1.5 text-right font-mono" style={{ color: pctColor(chg) }}>{pct(chg, 1)}</td>
                      <td className="px-2 py-1.5 text-right font-mono" style={{ color: pctColor(ex) }}>{pct(ex, 1)}</td>
                      <td className="px-3 py-1.5 text-right font-mono font-semibold" style={{ color: Math.abs(z || 0) >= 2 ? 'var(--accent-amber-text)' : 'var(--text-secondary)' }}>
                        {z == null ? '—' : z.toFixed(1)}
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="glass rounded-xl overflow-hidden">
              <h3 className="px-4 py-2.5 text-sm font-semibold border-b border-[var(--glass-border)]">事件</h3>
              <ul className="max-h-72 overflow-y-auto divide-y divide-[var(--glass-border)]">
                {(data?.events || []).length === 0 && <li className="px-4 py-3 text-xs text-[var(--text-muted)]">尚無</li>}
                {(data?.events || []).map((e) => (
                  <li key={e.id} className="px-4 py-2 text-xs">
                    <div className="flex gap-2 text-[var(--text-muted)]">
                      <span>{tpe(e.created_at)}</span>
                      <span style={{ color: e.urgency === 'high' ? 'var(--accent-danger-text)' : 'var(--accent-amber-text)' }}>{KIND[e.kind] || e.kind}</span>
                      {e.decision_id == null && <span>· 待處理</span>}
                    </div>
                    <div className="mt-0.5 text-[var(--text-body)]">{e.summary}</div>
                  </li>
                ))}
              </ul>
            </div>

            <div className="glass rounded-xl overflow-hidden">
              <div className="px-4 py-2.5 border-b border-[var(--glass-border)] flex items-center gap-2">
                <h3 className="text-sm font-semibold flex items-center gap-1.5"><Newspaper size={14} /> 新聞</h3>
                <button onClick={() => setNewsHeldOnly((v) => !v)} className="ml-auto text-xs text-[var(--accent-cyan-text)]">
                  {newsHeldOnly ? '只看持倉' : '持倉＋觀察'}
                </button>
              </div>
              <ul className="max-h-[32rem] overflow-y-auto divide-y divide-[var(--glass-border)]">
                {news.map((n) => (
                  <li key={n.id} className="px-4 py-2 text-xs">
                    <div className="flex items-center gap-2 text-[var(--text-muted)]">
                      <span className="font-semibold text-[var(--text-primary)]">{n.ticker}</span>
                      <span>{tpe(n.published_at || n.fetched_at)}</span>
                      {n.severity === 'high' && <span className="font-semibold text-[var(--accent-danger-text)]">重大</span>}
                      <span className="ml-auto truncate">{n.source}</span>
                    </div>
                    <a href={n.url} target="_blank" rel="noreferrer" className="mt-0.5 block text-[var(--text-body)] hover:underline">
                      {n.title} <ExternalLink size={10} className="inline" />
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
