import { Link } from 'wouter';
import Markdown from '../Markdown';
import BriefVersion from './BriefVersion';

// 影片筆記最上面的「30 秒看懂」：盤勢 → 講者結論 → 影片重點 → 個股看法 → 接下來盯什麼。
// 沒有盤勢的影片（訪談、專題）和還沒重新整理的舊筆記，就只有結論和重點。

const TONE = { 偏多: 'var(--color-positive)', 偏空: 'var(--color-negative)', 觀望: 'var(--accent-amber-text)', 中性: 'var(--color-muted)' };
const asList = (v) => (Array.isArray(v) ? v : v ? [v] : []);
const signed = (v) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(2)}%`;

const View = ({ children }) => (
    <span className="inline-block whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[13px] font-semibold" style={{ color: TONE[children], borderColor: 'currentColor' }}>{children}</span>
);

function Part({ title, aside, children }) {
    return (
        <section className="border-t border-[var(--color-rule)] px-5 py-5 sm:px-8 sm:py-6">
            <h3 className="mb-3 flex flex-wrap items-baseline gap-x-2.5 text-[15px] font-bold">{title}
                {aside && <span className="text-[13px] font-normal text-[var(--color-muted)]">{aside}</span>}</h3>
            {children}
        </section>
    );
}

export default function BriefCard({ note, stockHref = (t) => `/video-notes/stock/${t}` }) {
    const { tldr = {}, market = {}, calls = [], watch = [], tickers } = note;
    const indexes = market.indexes || [];
    const extras = Object.entries(tldr).filter(([k, v]) => !['核心主張', '核心重點', '操作建議'].includes(k) && asList(v).length);
    const advice = asList(tldr['操作建議']).flatMap(x => x.split(/；/)).map(x => x.trim()).filter(Boolean);
    return (
        <div className="overflow-hidden rounded-2xl border border-l-4 border-[var(--color-rule)] border-l-[var(--color-accent)] bg-[var(--color-surface)]">
            <div className="space-y-3 px-5 py-5 sm:px-8 sm:py-7">
                <h2 className="flex flex-wrap items-center gap-2.5 text-sm font-bold text-[var(--accent-cyan-text)]">
                    30 秒看懂<BriefVersion value={note.brief_version} />{market.stance && <span className="inline-flex items-center gap-1.5 font-normal text-[var(--color-muted)]">講者對大盤 <View>{market.stance}</View></span>}
                </h2>
                {tldr['核心主張'] && <div className="note-lead"><Markdown tickers={tickers}>{tldr['核心主張']}</Markdown></div>}
            </div>
            {market.summary && (
                <Part title="市場狀況" aside={market.date && `美股 ${market.date.slice(5).replace('-', '/')} ${market.weekly ? '當週漲跌' : '收盤'}`}>
                    {indexes.length > 0 && (
                        <dl className="mb-3 flex flex-wrap gap-x-7 gap-y-2">
                            {indexes.map(x => (
                                <div key={x.name}>
                                    <dt className="text-[13px] text-[var(--color-muted)]">{x.name}</dt>
                                    <dd className="tabular-nums"><b className="text-lg" style={{ color: x.change >= 0 ? 'var(--color-positive)' : 'var(--color-negative)' }}>{signed(x.change)}</b>
                                        <span className="ml-1.5 text-[13px] text-[var(--color-muted)]">{x.close.toLocaleString('en-US', { maximumFractionDigits: x.close < 100 ? 2 : 0 })}</span></dd>
                                </div>
                            ))}
                        </dl>
                    )}
                    <Markdown tickers={tickers}>{market.summary}</Markdown>
                </Part>
            )}
            {asList(tldr['核心重點']).length > 0 && (
                <Part title="影片重點">
                    <ol className="space-y-3">
                        {asList(tldr['核心重點']).map((p, i) => (
                            <li key={i} className="flex gap-4">
                                <span aria-hidden="true" className="note-number">{String(i + 1).padStart(2, '0')}</span>
                                <div className="note-mark min-w-0"><Markdown tickers={tickers}>{p}</Markdown></div>
                            </li>
                        ))}
                    </ol>
                </Part>
            )}
            {calls.length > 0 && (
                <Part title="個股看法">
                    <ul className="divide-y divide-[var(--color-rule)]">
                        {calls.map(c => (
                            <li key={c.標的} className="grid grid-cols-[4rem_4rem_minmax(0,1fr)] items-start gap-x-3 py-2.5 text-[15px] leading-relaxed first:pt-0 last:pb-0">
                                <Link href={stockHref(c.標的)} className="font-mono font-bold hover:underline">{c.標的}</Link>
                                <span><View>{c.看法}</View></span>
                                <span className="col-span-3 min-w-0 sm:col-span-1">
                                    {c.做法 && <b className="block font-semibold">{c.做法}</b>}
                                    <span className={c.做法 ? 'text-[var(--color-muted)]' : ''}>{c.理由}</span>
                                </span>
                            </li>
                        ))}
                    </ul>
                </Part>
            )}
            {advice.length > 0 && <Part title="操作建議"><Markdown tickers={tickers}>{advice.map(x => `- ${x}`).join('\n')}</Markdown></Part>}
            {watch.length > 0 && <Part title="接下來盯"><Markdown tickers={tickers}>{watch.slice(0, 3).map(w => `- **${w.時間} ${w.事件}**${w.看什麼 ? `：${w.看什麼}` : ''}`).join('\n')}</Markdown></Part>}
            {extras.map(([k, v]) => <Part key={k} title={k.replace(/_/g, ' ')}><Markdown tickers={tickers}>{asList(v).length > 1 ? v.map(x => `- ${x}`).join('\n') : asList(v)[0]}</Markdown></Part>)}
        </div>
    );
}
