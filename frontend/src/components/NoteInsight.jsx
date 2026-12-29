import { useState } from 'react';
import { ChevronDown } from 'lucide-react';

// 投資筆記旁邊的「見解」：Stock-Radar 自己查到的資料與看法（後端 src/analysis/note_check.py）。
// 有明確原文位置的查證跟在段落下方，其他見解留在文末。
// 順序照讀者要做的判斷排：結論 → 價位走到哪 → 看法 → 圖表 → 作者數字對照 → 全部資料。

const GROUPS = [
    { type: '存疑', title: '要小心', color: 'var(--color-warning)' },
    { type: '補充', title: '還該知道', color: 'var(--color-accent)' },
    { type: '支持', title: '站得住', color: 'var(--color-positive)' },
];
const VERDICTS = [
    { key: 'mismatch', label: '對不上', color: 'var(--color-negative)' },
    { key: 'unit', label: '單位矛盾', color: 'var(--color-warning)' },
    { key: 'close', label: '接近', color: 'var(--color-warning)' },
    { key: 'match', label: '對得上', color: 'var(--color-positive)' },
    { key: 'unverified', label: '查不到', color: 'var(--color-rule-strong)' },
];

const pct = (v, digits = 1) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(digits)}%`;
const money = (v) => {
    const a = Math.abs(v);
    const [div, unit] = a >= 1e12 ? [1e12, '兆'] : a >= 1e8 ? [1e8, '億'] : [1e4, '萬'];
    const n = v / div;
    return `${n.toLocaleString('en-US', { maximumFractionDigits: Math.abs(n) < 10 ? 2 : Math.abs(n) < 100 ? 1 : 0 })} ${unit}`;
};

function Section({ title, note, children }) {
    return (
        <section className="border-t border-[var(--color-rule)] px-5 py-5">
            <h3 className="text-[15px] font-semibold">{title}</h3>
            {note && <p className="mt-1 text-[13px] leading-snug text-[var(--color-muted)]">{note}</p>}
            <div className="mt-3.5">{children}</div>
        </section>
    );
}

function Fold({ title, children }) {
    const [open, setOpen] = useState(false);
    return (
        <section className="border-t border-[var(--color-rule)]">
            <button type="button" aria-expanded={open} onClick={() => setOpen(o => !o)}
                className="flex w-full items-center justify-between gap-3 whitespace-normal px-5 py-4 text-left text-[15px] font-semibold">
                {title}
                <ChevronDown size={16} aria-hidden="true" className={`shrink-0 text-[var(--color-muted)] transition-transform ${open ? 'rotate-180' : ''}`} />
            </button>
            {open && <div className="px-5 pb-5">{children}</div>}
        </section>
    );
}

// ── 價位階梯：作者的進出場、分析師目標、現價，由高到低 ──────────────────────

function ladderRows(data) {
    const { price, levels = [], view = {} } = data;
    if (price == null) return [];
    const rows = [{ price, label: '現價', now: true }];
    levels.forEach(lv => {
        const who = `${lv.horizon || ''}${lv.side === 'short' ? '做空' : ''}`;
        if (lv.entry) rows.push({ price: lv.entry, label: `作者${who}進場` });
        if (lv.stop) rows.push({ price: lv.stop, label: `作者${who}停損${lv.on_close ? '（看收盤）' : ''}`, hit: lv.stop_hit, on: lv.stop_hit_on, how: lv.on_close ? '收盤跌破' : '盤中碰到' });
        (lv.targets || []).forEach(t => rows.push({ price: t.price, label: `作者${who}停利`, hit: t.hit, on: t.hit_on }));
    });
    if (view.target?.mean) rows.push({ price: view.target.mean, label: '分析師平均目標價' });
    if (view.dcf?.moderate) rows.push({ price: view.dcf.moderate, label: 'Stock-Radar DCF（中性）' });
    if (view.high_52w) rows.push({ price: view.high_52w, label: '52 週最高', quiet: true });
    if (view.low_52w) rows.push({ price: view.low_52w, label: '52 週最低', quiet: true });
    return rows.sort((a, b) => b.price - a.price);
}

function Ladder({ data }) {
    const rows = ladderRows(data);
    return (
        <ol className="relative">
            <span aria-hidden="true" className="absolute bottom-4 left-[5px] top-4 w-px bg-[var(--color-rule-strong)]" />
            {rows.map((r, i) => (
                <li key={i} className={`relative grid grid-cols-[11px_1fr_auto_4.5rem] items-center gap-x-3 py-1.5 text-sm ${
                    r.now ? 'rounded-[var(--radius-control)] bg-[var(--color-accent-soft)] font-semibold' : ''}`}>
                    <span aria-hidden="true" className="h-[11px] w-[11px] rounded-full border-2 border-[var(--color-surface)]"
                        style={{ background: r.now ? 'var(--color-accent)' : 'var(--color-rule-strong)' }} />
                    <span className={r.quiet ? 'text-[var(--color-muted)]' : ''}>
                        {r.label}{r.hit && <b className="ml-1.5 text-[var(--color-negative)]">{r.on ? `${r.on.slice(5).replace('-', '/')} ${r.how || '盤中碰到'}` : '已觸及'}</b>}
                    </span>
                    <span className={`text-right font-mono tabular-nums ${r.quiet ? 'text-[var(--color-muted)]' : ''}`}>{r.price.toFixed(2)}</span>
                    <span className="pr-2 text-right font-mono text-[13px] tabular-nums text-[var(--color-muted)]">
                        {r.now ? '' : pct((r.price / data.price - 1) * 100)}
                    </span>
                </li>
            ))}
        </ol>
    );
}

// ── 重點數字 ─────────────────────────────────────────────────────────────────

function tiles({ price, view = {} }) {
    const out = [];
    const { pe = {}, peers, revenue_yoy: yoy, next_year_growth: next, target, surprises } = view;
    if (pe.this_year) {
        out.push({ label: '預估本益比', value: `${pe.this_year.toFixed(1)} 倍`,
            sub: [pe.next_year && `明年 ${pe.next_year.toFixed(1)} 倍`, peers && `同業中位 ${peers.fwd_pe.toFixed(1)} 倍`].filter(Boolean).join('，') });
    }
    if (yoy != null) out.push({ label: '最近一季營收年增', value: pct(yoy, 0), sub: next != null && `分析師預估下個年度 ${pct(next, 0)}` });
    if (target?.mean && price) out.push({ label: '分析師平均目標價', value: target.mean.toFixed(2), sub: `比現價${target.mean > price ? '高' : '低'} ${Math.abs((target.mean / price - 1) * 100).toFixed(1)}%` });
    if (surprises?.length) {
        const s = surprises[0];
        const diff = (s.actual / s.estimate - 1) * 100;
        out.push({ label: '最近一季每股盈餘', value: s.actual.toFixed(2), sub: `${diff >= 0 ? '高於' : '低於'}預估 ${s.estimate.toFixed(2)}（${pct(diff)}）` });
    }
    return out;
}

function Tiles({ data }) {
    return (
        <dl className="grid grid-cols-2 gap-px overflow-hidden border-t border-[var(--color-rule)] bg-[var(--color-rule)]">
            {tiles(data).map(t => (
                <div key={t.label} className="bg-[var(--color-surface)] px-5 py-4">
                    <dt className="text-[13px] text-[var(--color-muted)]">{t.label}</dt>
                    <dd className="mt-1 text-[22px] font-semibold leading-tight tracking-tight">{t.value}</dd>
                    {t.sub && <dd className="mt-1 text-[13px] leading-snug text-[var(--color-muted)]">{t.sub}</dd>}
                </div>
            ))}
        </dl>
    );
}

// ── 圖 ───────────────────────────────────────────────────────────────────────

const ESTIMATE = 'color-mix(in oklch, var(--color-accent) 35%, var(--color-surface))';

function Quarters({ rows, currency }) {
    const max = Math.max(...rows.map(r => r.revenue));
    const lastActual = rows.findLastIndex(r => !r.estimate);
    return (
        <>
            <div className="flex h-36 items-end gap-0.5" role="group" aria-label="各季營收">
                {rows.map((r, i) => {
                    const text = `${r.label}${r.estimate ? '（預估）' : ''}：營收 ${money(r.revenue)}${currency === 'USD' ? '美元' : ` ${currency}`}${r.net_income != null ? `，淨利 ${money(r.net_income)}` : ''}`;
                    return (
                        <div key={r.label} tabIndex={0} aria-label={text} className="group relative flex h-full flex-1 flex-col items-center justify-end">
                            <span role="tooltip" className={`pointer-events-none absolute top-0 z-10 hidden w-max max-w-[13rem] rounded-[var(--radius-control)] bg-[var(--color-graphite)] px-2.5 py-1.5 text-[12px] leading-snug text-white group-hover:block group-focus:block ${
                                i < rows.length / 2 ? 'left-0' : 'right-0'}`}>{text}</span>
                            {(i === lastActual || i === rows.length - 1 || i === 0) && (
                                <span className="mb-1 whitespace-nowrap text-[12px] font-medium tabular-nums">{money(r.revenue)}</span>
                            )}
                            <span className="w-6 max-w-[70%] rounded-t"
                                style={{ height: `${(r.revenue / max) * 78}%`, background: r.estimate ? ESTIMATE : 'var(--color-accent)' }} />
                        </div>
                    );
                })}
            </div>
            <div className="flex gap-0.5 border-t border-[var(--color-rule-strong)] pt-1.5">
                {rows.map(r => {
                    const [fy, q] = r.label.split(' ');
                    return <span key={r.label} className="flex-1 text-center text-[11px] leading-tight text-[var(--color-muted)]">{q}<br />{fy}</span>;
                })}
            </div>
            <p className="mt-2.5 flex gap-4 text-[12px] text-[var(--color-muted)]">
                <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-sm bg-[var(--color-accent)]" />已公布</span>
                <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-sm" style={{ background: ESTIMATE }} />分析師預估</span>
            </p>
        </>
    );
}

function Seasonality({ data }) {
    const max = Math.max(...data.years.map(y => Math.abs(y.ret)), 1);
    return (
        <ul className="space-y-1.5">
            {data.years.map(y => (
                <li key={y.label} title={`相對 SPY ${pct(y.excess)}`} className="grid grid-cols-[4rem_1fr_3.75rem] items-center gap-2 text-[13px]">
                    <span className="text-[var(--color-muted)]">{y.label.replace(' 年', '')}</span>
                    <span className="relative h-4">
                        <i className="absolute inset-y-[-3px] left-1/2 w-px bg-[var(--color-rule-strong)]" />
                        <i className={`absolute inset-y-0.5 ${y.ret >= 0 ? 'left-1/2 rounded-r' : 'right-1/2 rounded-l'}`}
                            style={{ width: `${(Math.abs(y.ret) / max) * 48}%`, background: y.ret >= 0 ? 'var(--color-positive)' : 'var(--color-negative)' }} />
                    </span>
                    <span className="text-right font-mono tabular-nums">{pct(y.ret)}</span>
                </li>
            ))}
        </ul>
    );
}

function Surprises({ rows }) {
    return (
        <table className="w-full text-sm tabular-nums">
            <thead>
                <tr className="text-[12px] text-[var(--color-muted)]">
                    <th className="pb-1.5 text-left font-medium">季底</th>
                    <th className="pb-1.5 text-right font-medium">實際</th>
                    <th className="pb-1.5 text-right font-medium">預估</th>
                    <th className="pb-1.5 text-right font-medium">差距</th>
                </tr>
            </thead>
            <tbody>
                {rows.map(r => {
                    const diff = (r.actual / r.estimate - 1) * 100;
                    return (
                        <tr key={r.end} className="border-t border-[var(--color-rule)]">
                            <td className="py-1.5">{r.end.slice(0, 7)}</td>
                            <td className="py-1.5 text-right font-mono font-semibold">{r.actual.toFixed(2)}</td>
                            <td className="py-1.5 text-right font-mono text-[var(--color-muted)]">{r.estimate.toFixed(2)}</td>
                            <td className="py-1.5 text-right font-mono" style={{ color: diff >= 0 ? 'var(--color-positive)' : 'var(--color-negative)' }}>{pct(diff)}</td>
                        </tr>
                    );
                })}
            </tbody>
        </table>
    );
}

// ── 看法、作者數字對照、全部資料 ─────────────────────────────────────────────

function findingSource(data) {
    const source = Object.fromEntries((data.facts || []).map(f => [f.id, f.source]));
    return (refs) => [...new Set(refs.flatMap(r => (source[r] || (r.startsWith('C') ? '筆記數字對照' : '作者價位')).split('，')))].join('、');
}

export function ParagraphInsight({ data, date }) {
    const from = findingSource(data);
    const finding = (f, i) => (
        <div key={i} className="mb-2 last:mb-0">
            <div className="flex flex-wrap items-baseline gap-x-2 text-[13px]">
                <b className="text-[var(--accent-cyan-text)]">Stock-Radar · {data.ticker}</b>
                <span className="font-semibold" style={{ color: GROUPS.find(g => g.type === f.type)?.color }}>{f.type}</span>
                <span className="text-xs text-[var(--color-muted)]">{date} · {from(f.refs)}</span>
            </div>
            <p className="mt-1">{f.text}</p>
        </div>
    );
    return (
        <aside aria-label={data.ticker + ' 段落查證'} className="paragraph-insight">
            {data.findings.slice(0, 1).map(finding)}
            {data.findings.length > 1 && (
                <details>
                    <summary className="cursor-pointer text-[13px] font-semibold text-[var(--accent-cyan-text)]">
                        其他 {data.findings.length - 1} 則 {data.ticker} 補充
                    </summary>
                    {data.findings.slice(1).map(finding)}
                </details>
            )}
            {data.claims.length > 0 && (
                <details open={data.claims.some(c => ['mismatch', 'unit'].includes(c.verdict))}>
                    <summary className="cursor-pointer text-[13px] font-semibold text-[var(--accent-cyan-text)]">
                        Stock-Radar · {data.ticker} 數字對照（{data.claims.length}）
                    </summary>
                    <div className="mt-2"><Claims claims={data.claims} /></div>
                </details>
            )}
        </aside>
    );
}

function Findings({ data }) {
    const from = findingSource(data);
    return GROUPS.map(g => {
        const rows = data.findings.filter(f => f.type === g.type);
        return rows.length > 0 && (
            <div key={g.type} className="mt-5 first:mt-0">
                <h4 className="flex items-center gap-2 text-[14px] font-semibold">
                    <i aria-hidden="true" className="h-2.5 w-2.5 rounded-full" style={{ background: g.color }} />{g.title}
                </h4>
                <ul className="mt-2 space-y-3">
                    {rows.map((f, i) => (
                        <li key={i} className="text-[15px] leading-relaxed">
                            {f.text}
                            <span className="mt-0.5 block text-[12px] text-[var(--color-muted)]">{from(f.refs)}</span>
                        </li>
                    ))}
                </ul>
            </div>
        );
    });
}

function Claims({ claims }) {
    const order = VERDICTS.map(v => v.key);
    const rows = [...claims].sort((a, b) => order.indexOf(a.verdict) - order.indexOf(b.verdict));
    const verdict = Object.fromEntries(VERDICTS.map(v => [v.key, v]));
    return (
        <ul>
            {rows.map(c => (
                <li key={c.id} title={c.quote} className="border-t border-[var(--color-rule)] py-2.5 first:border-t-0 first:pt-0">
                    <div className="flex items-baseline justify-between gap-3 text-sm">
                        <span>{c.topic}</span>
                        <span className="flex shrink-0 items-center gap-1.5 text-[12px] text-[var(--color-muted)]">
                            <i aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: verdict[c.verdict].color }} />{verdict[c.verdict].label}
                        </span>
                    </div>
                    <div className="mt-0.5 text-[13px] tabular-nums text-[var(--color-muted)]">
                        作者 <b className="font-semibold text-[var(--color-ink)]">{c.value}</b>
                        {c.actual && <>，查到 <b className="font-semibold text-[var(--color-ink)]">{c.actual}</b>{c.estimate && '（分析師預估）'}</>}
                    </div>
                </li>
            ))}
        </ul>
    );
}

function VerdictBar({ claims }) {
    const parts = VERDICTS.map(v => ({ ...v, n: claims.filter(c => c.verdict === v.key).length })).filter(v => v.n || v.key === 'mismatch');
    return (
        <>
            <div className="flex h-2 gap-0.5 overflow-hidden rounded-full" aria-hidden="true">
                {parts.filter(p => p.n).map(p => <i key={p.key} style={{ flex: p.n, background: p.color }} />)}
            </div>
            <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-[var(--color-muted)]">
                {parts.map(p => (
                    <span key={p.key} className="flex items-center gap-1.5">
                        <i aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: p.color }} />{p.label} <b className="font-semibold text-[var(--color-ink)]">{p.n}</b>
                    </span>
                ))}
            </p>
        </>
    );
}

function Facts({ facts, missing }) {
    const groups = [...new Set(facts.map(f => f.group))];
    return (
        <div className="space-y-4">
            {groups.map(g => (
                <div key={g}>
                    <h4 className="text-[13px] font-semibold text-[var(--color-muted)]">{g}</h4>
                    <ul className="mt-1 divide-y divide-[var(--color-rule)] text-[13px] leading-relaxed">
                        {facts.filter(f => f.group === g).map(f => (
                            <li key={f.id} className="py-1.5">{f.text}<span className="ml-1.5 text-[var(--color-muted)]">{f.source}</span></li>
                        ))}
                    </ul>
                </div>
            ))}
            {missing?.length > 0 && <p className="text-[13px] text-[var(--color-muted)]">沒查到：{missing.join('；')}</p>}
        </div>
    );
}

function TickerInsight({ data }) {
    const { view = {}, claims = [], findings = [], facts = [] } = data;
    const season = view.seasonality;
    return (
        <>
            <div className="px-5 pb-5 pt-4">
                <p className="flex flex-wrap items-baseline gap-x-2">
                    <b className="font-mono text-lg">{data.ticker}</b>
                    <span className="text-[13px] text-[var(--color-muted)]">{data.name}</span>
                </p>
                {data.summary && <p className="mt-2 text-[17px] font-semibold leading-relaxed">{data.summary}</p>}
            </div>
            <Tiles data={data} />
            {findings.length > 0 && <section aria-label="看法" className="border-t border-[var(--color-rule)] px-5 py-5"><Findings data={data} /></section>}
            {data.price != null && <Section title="價位走到哪" note="百分比是離現價多遠"><Ladder data={data} /></Section>}
            {view.quarters?.length > 2 && <Section title="每季營收" note={`單位：${view.currency === 'USD' ? '美元' : view.currency}`}><Quarters rows={view.quarters} currency={view.currency} /></Section>}
            {view.surprises?.length > 1 && <Section title="每股盈餘對市場預估"><Surprises rows={view.surprises} /></Section>}
            {season && (
                <Section title={`過去每年 ${season.from.replace('-', '/')} 到 ${season.to.replace('-', '/')} 的漲跌`}
                    note={`中位數 ${pct(season.median)}，樣本只有 ${season.years.length} 年`}>
                    <Seasonality data={season} />
                </Section>
            )}
            {claims.length > 0 && (
                <>
                    <Section title={`作者的 ${claims.length} 個數字，查證結果`}><VerdictBar claims={claims} /></Section>
                    <Fold title="逐筆對照"><Claims claims={claims} /></Fold>
                </>
            )}
            <Fold title={`查到的 ${facts.length} 項資料`}><Facts facts={facts} missing={data.missing} /></Fold>
        </>
    );
}

export default function NoteInsight({ check }) {
    const [active, setActive] = useState(0);
    const tickers = check?.tickers || [];
    if (!tickers.length) {
        return (
            <p className="px-5 py-10 text-center text-sm text-[var(--color-muted)]">
                {check ? '這篇沒有可以查證的個股。' : '這篇還沒查證，筆記裡目前只有作者的說法。'}
            </p>
        );
    }
    return (
        <>
            {tickers.length > 1 && (
                <div role="group" aria-label="選擇個股" className="flex flex-wrap gap-2 px-5 pt-4">
                    {tickers.map((t, i) => (
                        <button key={t.ticker} type="button" aria-pressed={i === active} onClick={() => setActive(i)}
                            className={`rounded-[var(--radius-control)] border px-3 py-1.5 font-mono text-[13px] font-semibold ${i === active
                                ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)]' : 'border-[var(--color-rule)] text-[var(--color-muted)]'}`}>
                            {t.ticker}
                        </button>
                    ))}
                </div>
            )}
            {check.unit_conflicts?.length > 0 && (
                <p className="mx-5 mt-4 rounded-[var(--radius-control)] bg-[var(--color-warning-soft)] px-3.5 py-3 text-[13px] leading-relaxed">
                    <b>筆記的單位有誤：</b>{check.unit_conflicts.join('、')} 這些金額同時寫成「億」和「B（十億）」，差了 10 倍。多半是整理時換算錯，不是作者寫錯，請對照原文。
                </p>
            )}
            <TickerInsight key={tickers[active].ticker} data={tickers[active]} />
            {check.others?.length > 0 && <p className="border-t border-[var(--color-rule)] px-5 py-4 text-[13px] text-[var(--color-muted)]">這篇也提到、但沒查：{check.others.join('、')}</p>}
        </>
    );
}
