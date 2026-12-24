import { useEffect, useMemo, useState } from 'react';
import { Link } from 'wouter';
import './reading.css';
import { ExternalLink, Search } from 'lucide-react';

// 筆記庫：搜尋、分類標籤、縮圖卡片。影片筆記和投資筆記共用，版面跟 digital_KOL 的筆記庫一致。
// rows：{ key, href, title, summary, cover, group, topic, tickers, date }

const PAGE = 20;

const chip = (on) => `inline-flex min-h-[2.25rem] shrink-0 items-center gap-2 rounded-full border px-3.5 text-[13px] font-medium ${on
    ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)] text-[var(--color-ink)]'
    : 'border-[var(--color-rule)] bg-[var(--color-surface)] text-[var(--color-ink)]'}`;

export function NoteGrid({ rows }) {
    return (
        <ul className="library-grid">
            {rows.map(r => {
                const body = (
                    <>
                        <div className="library-thumb">{r.cover}</div>
                        <div className="library-copy">
                            <h3>{r.title}</h3>
                            <div className="library-meta">{r.group}<span aria-hidden="true"> · </span><time>{r.date}</time></div>
                            {r.summary && <p className="line-clamp-3">{r.summary}</p>}
                            <div className="library-tags">
                                {r.category && <span className="library-kind"><r.category.icon size={12} />{r.category.label}</span>}
                                {r.hasNote === false && (
                                    <span className="inline-flex items-center gap-1 opacity-75">
                                        尚無筆記{r.external && <ExternalLink size={11} aria-hidden="true" />}
                                    </span>
                                )}
                                {r.topic && <span title={r.topic}>{r.topic}</span>}
                                {r.tickers?.slice(0, 4).map(t => <span key={t} className="font-mono">{t}</span>)}
                                {r.tickers?.length > 4 && <span>+{r.tickers.length - 4}</span>}
                            </div>
                        </div>
                    </>
                );
                return (
                    <li key={r.key || r.href}>
                        {r.external ? (
                            <a href={r.href} target="_blank" rel="noreferrer" className="library-card" aria-label={`開啟原文：${r.title}`}>
                                {body}
                            </a>
                        ) : (
                            <Link href={r.href} className="library-card" aria-label={`閱讀筆記：${r.title}`}>
                                {body}
                            </Link>
                        )}
                    </li>
                );
            })}
        </ul>
    );
}

export function Segmented({ label, options, value, onChange }) {
    return (
        <div role="group" aria-label={label} className="inline-flex rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-paper-3)] p-0.5">
            {options.map(o => (
                <button key={o.key} type="button" aria-pressed={o.key === value} aria-label={o.name} onClick={() => onChange(o.key)}
                    className={`inline-flex min-h-[2.125rem] items-center gap-1.5 rounded-[calc(var(--radius-control)-2px)] px-3 text-[13px] font-medium ${o.key === value
                        ? 'bg-[var(--color-surface-raised)] text-[var(--color-ink)] ring-1 ring-[var(--color-rule)]' : 'text-[var(--color-muted)]'}`}>
                    {o.label}
                </button>
            ))}
        </div>
    );
}

export function LibraryHead({ title, count, unit = '篇', children }) {
    return (
        <header className="library-heading flex flex-wrap items-center justify-between gap-3 border-b border-[var(--color-rule)] pb-4">
            <h1 className="flex items-baseline gap-2.5 text-2xl font-bold tracking-tight">
                {title}{count != null && <span className="font-mono text-[13px] font-normal text-[var(--color-muted)]">{count} {unit}</span>}
            </h1>
            {children}
        </header>
    );
}

function monthKey(date) {
    const s = String(date || '').trim();
    return /^\d{4}-\d{2}/.test(s) ? s.slice(0, 7) : 'undated';
}

function monthLabel(key) {
    if (key === 'undated') return '未標日期';
    const [y, m] = key.split('-');
    return `${y} 年 ${Number(m)} 月`;
}

export default function NoteLibrary({ rows, groupLabel, placeholder, externalQuery, showGroups = true }) {
    const [innerQuery, setInnerQuery] = useState('');
    const [group, setGroup] = useState('');
    const [month, setMonth] = useState('');
    const [noteFilter, setNoteFilter] = useState('all');
    const [limit, setLimit] = useState(PAGE);
    const query = externalQuery !== undefined ? externalQuery : innerQuery;
    useEffect(() => {
        if (externalQuery !== undefined) setLimit(PAGE);
    }, [externalQuery]);
    const hasUnnoted = useMemo(() => rows.some(r => r.hasNote === false), [rows]);
    const notedCount = useMemo(() => rows.filter(r => r.hasNote !== false).length, [rows]);
    const groups = useMemo(() => {
        const count = new Map();
        rows.forEach(r => r.group && count.set(r.group, (count.get(r.group) || 0) + 1));
        return [...count].sort((a, b) => b[1] - a[1]);
    }, [rows]);
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const baseFound = useMemo(() => rows.filter(r => (!group || r.group === group)
        && (noteFilter === 'all' || (noteFilter === 'noted' ? r.hasNote !== false : r.hasNote === false))
        && words.every(w => `${r.title} ${r.summary} ${r.group} ${r.topic} ${(r.tickers || []).join(' ')}`.toLowerCase().includes(w))), [rows, group, noteFilter, query]);
    const months = useMemo(() => {
        const count = new Map();
        baseFound.forEach(r => {
            const k = monthKey(r.date);
            count.set(k, (count.get(k) || 0) + 1);
        });
        return [...count].sort((a, b) => (a[0] === 'undated' ? 1 : b[0] === 'undated' ? -1 : b[0].localeCompare(a[0])));
    }, [baseFound]);
    const found = useMemo(() => (month ? baseFound.filter(r => monthKey(r.date) === month) : baseFound), [baseFound, month]);
    const visible = found.slice(0, limit);
    const sections = useMemo(() => {
        const map = new Map();
        for (const r of visible) {
            const k = monthKey(r.date);
            if (!map.has(k)) map.set(k, []);
            map.get(k).push(r);
        }
        return [...map];
    }, [visible]);

    const showToolbar = externalQuery === undefined || months.length > 1 || hasUnnoted;

    return (
        <div className="library-results space-y-5">
            {showToolbar && (
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2.5">
                        {externalQuery === undefined && (
                            <label className="relative block w-full max-w-md flex-1">
                                <span className="sr-only">搜尋筆記</span>
                                <Search size={16} aria-hidden="true" className="absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--color-muted)]" />
                                <input type="search" value={innerQuery} onChange={e => { setInnerQuery(e.target.value); setLimit(PAGE); }} placeholder={placeholder}
                                    style={{ paddingLeft: '2.5rem' }}
                                    className="min-h-[2.75rem] w-full rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] pr-3 text-[15px] text-[var(--color-ink)]" />
                            </label>
                        )}
                        {months.length > 1 && (
                            <label className="flex items-center gap-1.5 text-sm text-[var(--color-muted)]">
                                <span className="sr-only">依月份篩選</span>
                                <select
                                    value={month}
                                    onChange={e => { setMonth(e.target.value); setLimit(PAGE); }}
                                    className="min-h-[2.5rem] rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] px-3 text-sm text-[var(--color-ink)]"
                                >
                                    <option value="">所有月份（{baseFound.length}）</option>
                                    {months.map(([k, n]) => (
                                        <option key={k} value={k}>{monthLabel(k)} · {n} 篇</option>
                                    ))}
                                </select>
                            </label>
                        )}
                    </div>
                    {hasUnnoted && (
                        <Segmented
                            label="筆記狀態"
                            value={noteFilter}
                            onChange={v => { setNoteFilter(v); setLimit(PAGE); }}
                            options={[
                                { key: 'all', label: `全部 ${rows.length}` },
                                { key: 'noted', label: `已有筆記 ${notedCount}` },
                                { key: 'unnoted', label: `尚無筆記 ${rows.length - notedCount}` },
                            ]}
                        />
                    )}
                </div>
            )}
            {showGroups && groups.length > 0 && (
                <div role="group" aria-label={groupLabel} className="flex gap-2 overflow-x-auto pb-1">
                    {[['', rows.length], ...groups].map(([name, n]) => (
                        <button key={name} type="button" aria-pressed={group === name} onClick={() => { setGroup(name); setMonth(''); setLimit(PAGE); }} className={chip(group === name)}>
                            {name || `全部${groupLabel}`}<span className="tabular-nums text-[var(--color-muted)]">{n}</span>
                        </button>
                    ))}
                </div>
            )}
            {sections.length > 0 && (
                <div className="space-y-7">
                    {sections.map(([key, list]) => (
                        <section key={key} aria-label={monthLabel(key)} className="space-y-3">
                            <h2 className="flex items-baseline gap-2 border-b border-[var(--color-rule)] pb-2 text-base font-bold text-[var(--color-ink)]">
                                <span>{monthLabel(key)}</span>
                                <span className="font-mono text-xs font-normal text-[var(--color-muted)]">{list.length} 篇</span>
                            </h2>
                            <NoteGrid rows={list} />
                        </section>
                    ))}
                </div>
            )}
            {!found.length && <p role="status" className="py-12 text-center text-[var(--color-muted)]">找不到符合的筆記，換個關鍵字或分類試試。</p>}
            {found.length > limit && (
                <button type="button" onClick={() => setLimit(n => n + PAGE)} className="min-h-[2.75rem] w-full text-sm text-[var(--accent-cyan-text)] hover:underline">
                    再顯示 {Math.min(PAGE, found.length - limit)} 篇（還有 {found.length - limit} 篇）
                </button>
            )}
        </div>
    );
}
