import { useMemo, useState } from 'react';
import { Link } from 'wouter';
import './reading.css';
import './noteLibrary.css';
import ReadToggle from './ReadToggle';
import BriefVersion from './BriefVersion';
import { BRIEF_LABELS } from './briefLabels';
import { useNoteReads } from './noteReads';
import { Circle, CircleCheck, ExternalLink, LayoutGrid, List, Search, SlidersHorizontal, X } from 'lucide-react';

// 筆記庫：版面參考 Paper Atlas 的論文庫（單列工具列、左側分類、右側清單／卡片）。
// 筆記庫首頁與投資、影片、Podcast 三個分頁共用。
// rows：{ key, href, title, summary, cover, group, topic, tickers, date, hasNote, external, category, readKey }
// kinds：[{ key, label, icon }]，只有混合多種筆記的首頁會傳；目前選的類型由呼叫端（網址）決定。

const PAGE = 30;
const PREVIEW = 6;          // 看板每欄先放幾張
const FACET = 8;            // 側欄每組先列幾項
const VIEW_KEY = 'stockradar.noteView';
const SORTS = { newest: '最新在前', oldest: '最舊在前', title: '標題' };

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
        <header className="library-heading flex flex-wrap items-center justify-between gap-3">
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

// 今年的省略年份
function shortDate(date) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(date || '');
    if (!m) return date || '未標日期';
    const day = `${Number(m[2])}/${Number(m[3])}`;
    return Number(m[1]) === new Date().getFullYear() ? day : `${m[1]}/${day}`;
}

// 早期投資筆記的分類填的是「2025-07」「2025 Q2」，跟日期重複，不當主題顯示
const topicOf = (r) => (/^\d{4}([-\s]|$)/.test(r.topic || '') ? '' : r.topic);

const searchText = (r) => (r.search || [r.title, r.summary, r.group, r.topic, ...(r.tickers || [])].join(' ')).toLowerCase();

function countBy(rows, keyOf) {
    const count = new Map();
    rows.forEach(r => { const k = keyOf(r); if (k) count.set(k, (count.get(k) || 0) + 1); });
    return count;
}

function savedView() {
    try { return localStorage.getItem(VIEW_KEY) === 'cards' ? 'cards' : 'list'; } catch { return 'list'; }
}

function NoteLink({ row, className }) {
    return row.external
        ? <a href={row.href} target="_blank" rel="noreferrer" className={className}>{row.title}<ExternalLink size={14} role="img" aria-label="（開啟原文）" /></a>
        : <Link href={row.href} className={className}>{row.title}</Link>;
}

const itemClass = (base, row, read) => `${base}${row.hasNote === false ? ' is-unnoted' : ''}${read ? ' is-read' : ''}`;

function NoteRow({ row, showKind, onTicker, read, onToggle }) {
    const topic = topicOf(row);
    return (
        <li className={itemClass('nl-item', row, read)}>
            <div className="nl-thumb" aria-hidden="true">{row.cover}</div>
            <div className="nl-body">
                <h3><NoteLink row={row} className="nl-title" /></h3>
                {row.summary && <p className="nl-summary">{row.summary}</p>}
                <div className="nl-meta">
                    {showKind && row.category && <span>{row.category.label}</span>}
                    {row.group && <span>{row.group}</span>}
                    {topic && <span>{topic}</span>}
                    <time dateTime={row.date}>{shortDate(row.date)}</time>
                    {row.hasNote === false && <span>尚無筆記</span>}
                    {row.brief && <span><BriefVersion value={row.brief} /></span>}
                </div>
                {row.tickers?.length > 0 && (
                    <div className="nl-tags">
                        {row.tickers.slice(0, 6).map(t => (
                            <button key={t} type="button" title={`只看提到 ${t} 的筆記`} onClick={() => onTicker(t)}>{t}</button>
                        ))}
                        {row.tickers.length > 6 && <span>+{row.tickers.length - 6}</span>}
                    </div>
                )}
            </div>
            {onToggle && <ReadToggle read={read} onToggle={onToggle} />}
        </li>
    );
}

function NoteCard({ row, read, onToggle }) {
    return (
        <li className={itemClass('nl-card', row, read)}>
            <div className="nl-thumb" aria-hidden="true">{row.cover}</div>
            <div className="nl-body">
                <p className="nl-source">{row.group}</p>
                <h3><NoteLink row={row} className="nl-title" /></h3>
                {row.summary && <p className="nl-summary">{row.summary}</p>}
                <div className="nl-foot">
                    <time dateTime={row.date}>{shortDate(row.date)}</time>
                    <span>{row.hasNote === false ? '尚無筆記' : row.tickers?.slice(0, 3).join(' · ')}</span>
                    <BriefVersion value={row.brief} />
                    {onToggle && <ReadToggle read={read} onToggle={onToggle} />}
                </div>
            </div>
        </li>
    );
}

function Option({ label, count, icon: Icon, pressed, onClick }) {
    return (
        <button type="button" className="nl-opt" aria-pressed={pressed} title={label} onClick={onClick}>
            {Icon && <Icon size={16} aria-hidden="true" />}
            <span className="lbl">{label}</span><span className="cnt">{count}</span>
        </button>
    );
}

function Facet({ title, options, value, onChange }) {
    const [open, setOpen] = useState(false);
    // 選中的項目就算排在後面也要看得到
    const shown = open ? options : options.filter((o, i) => i < FACET || o.key === value);
    if (!options.length) return null;
    return (
        <div className="nl-group" role="group" aria-label={title}>
            <div className="nl-group-head">{title}</div>
            {shown.map(o => <Option key={o.key} label={o.label} count={o.count} icon={o.icon} pressed={o.key === value} onClick={() => onChange(o.key === value ? '' : o.key)} />)}
            {options.length > FACET && (
                <button type="button" className="nl-more" aria-expanded={open} onClick={() => setOpen(!open)}>
                    {open ? '收合' : `顯示全部 ${options.length} 項`}
                </button>
            )}
        </div>
    );
}

export default function NoteLibrary({ rows, groupLabel = '來源', placeholder, kinds, kind = '', onKind, sideFooter }) {
    const [query, setQuery] = useState('');
    const [group, setGroup] = useState('');
    const [month, setMonth] = useState('');
    const [status, setStatus] = useState('');
    const [noted, setNoted] = useState('');
    const [brief, setBrief] = useState('');
    const { ready, reads, failed, toggle } = useNoteReads();
    const [sort, setSort] = useState('newest');
    const [view, setView] = useState(savedView);
    const [showSide, setShowSide] = useState(false);
    const [limit, setLimit] = useState(PAGE);
    const cards = view === 'cards';

    // 任何條件一變就從第一頁看起
    const pick = (setter) => (value) => { setter(value); setLimit(PAGE); };
    const pickKind = (value) => { onKind?.(value); setGroup(''); setMonth(''); setLimit(PAGE); };
    const clearSide = () => { setNoted(''); setBrief(''); pickKind(''); };
    const clear = () => { setQuery(''); setStatus(''); clearSide(); };
    const pickView = (value) => {
        setView(value);
        try { localStorage.setItem(VIEW_KEY, value); } catch { /* 存不了就只在這次有效 */ }
    };

    const indexed = useMemo(() => rows.map(r => ({ row: r, text: searchText(r), month: monthKey(r.date) })), [rows]);
    const { found, counts } = useMemo(() => {
        const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const hit = indexed.filter(x => words.every(w => x.text.includes(w)));
        // 每組數字都套用「其他組」的條件，點下去看到幾篇就寫幾篇
        const pass = (skip) => hit.filter(({ row, month: m }) =>
            (skip === 'kind' || !kind || row.category?.key === kind)
            && (skip === 'kind' || skip === 'group' || !group || row.group === group)
            && (skip === 'kind' || skip === 'month' || !month || m === month)
            && (skip === 'noted' || !noted || (noted === 'yes') === (row.hasNote !== false))
            && (skip === 'brief' || !brief || row.brief === brief)
            && (skip === 'status' || !status || (status === 'read') === Boolean(reads?.has(row.readKey))));
        const byStatus = pass('status');
        const read = byStatus.filter(x => reads?.has(x.row.readKey)).length;
        const byNoted = pass('noted');
        const withNote = byNoted.filter(x => x.row.hasNote !== false).length;
        const byKind = pass('kind');
        return {
            found: pass().map(x => x.row),
            counts: {
                all: byStatus.length, read, unread: byStatus.length - read,
                noted: withNote, unnoted: byNoted.length - withNote,
                total: byKind.length,
                kinds: countBy(byKind, x => x.row.category?.key),
                groups: countBy(pass('group'), x => x.row.group),
                briefs: countBy(pass('brief'), x => x.row.brief),
                months: countBy(pass('month'), x => x.month),
            },
        };
    }, [indexed, query, kind, group, month, status, noted, brief, reads]);

    const sorted = useMemo(() => {
        const date = (r) => r.date || '';
        const by = {
            newest: (a, b) => date(b).localeCompare(date(a)) || Number(b.hasNote !== false) - Number(a.hasNote !== false),
            oldest: (a, b) => (date(a) || '9999').localeCompare(date(b) || '9999'),
            title: (a, b) => (a.title || '').localeCompare(b.title || '', 'zh-Hant'),
        };
        return [...found].sort(by[sort]);
    }, [found, sort]);

    const hasUnnoted = useMemo(() => rows.some(r => r.hasNote === false), [rows]);
    const groupOptions = [...counts.groups].sort((a, b) => b[1] - a[1]).map(([key, count]) => ({ key, label: key, count }));
    const monthOptions = [...counts.months]
        .sort(([a], [b]) => (a === 'undated' ? 1 : b === 'undated' ? -1 : b.localeCompare(a)))
        .map(([key, count]) => ({ key, label: monthLabel(key), count }));
    const kindOptions = (kinds || []).map(k => ({ ...k, count: counts.kinds.get(k.key) || 0 }));

    const notedOptions = hasUnnoted ? [
        { key: 'yes', label: '已有筆記', count: counts.noted }, { key: 'no', label: '尚無筆記', count: counts.unnoted },
    ] : [];
    const briefOptions = Object.entries(BRIEF_LABELS).filter(([key]) => counts.briefs.has(key) || key === brief)
        .map(([key, label]) => ({ key, label, count: counts.briefs.get(key) || 0 }));
    const marks = (r) => (ready && r.readKey ? { read: reads.has(r.readKey), onToggle: () => toggle(r.readKey) } : {});

    const board = cards && kinds && !kind;
    const chips = [
        kind && { label: kinds?.find(k => k.key === kind)?.label, off: () => pickKind('') },
        noted && { label: noted === 'yes' ? '已有筆記' : '尚無筆記', off: () => pick(setNoted)('') },
        brief && { label: BRIEF_LABELS[brief], off: () => pick(setBrief)('') },
        group && { label: group, off: () => pick(setGroup)('') },
        month && { label: monthLabel(month), off: () => pick(setMonth)('') },
    ].filter(Boolean);
    const onTicker = (t) => { pick(setQuery)(t); window.scrollTo(0, 0); };

    return (
        <div className="note-library">
            <div className="nl-bar">
                {ready && (
                    <div className="nl-seg nl-status" role="group" aria-label="閱讀狀態">
                        {[['', '全部', counts.all], ['unread', '未讀', counts.unread, Circle], ['read', '已讀', counts.read, CircleCheck]].map(([key, label, n, Icon]) => (
                            <button key={key} type="button" aria-pressed={status === key} onClick={() => pick(setStatus)(key)}>{Icon && <Icon size={15} className={key} aria-hidden="true" />}{label}<span>{n}</span></button>
                        ))}
                    </div>
                )}
                <label className="nl-search">
                    <Search size={16} aria-hidden="true" />
                    <input type="search" aria-label="搜尋筆記" value={query} placeholder={placeholder} onChange={e => pick(setQuery)(e.target.value)} />
                </label>
                <select aria-label="排序" value={sort} onChange={e => pick(setSort)(e.target.value)}>
                    {Object.entries(SORTS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
                <div className="nl-seg nl-view" role="group" aria-label="呈現方式">
                    <button type="button" aria-label="列表" title="列表" aria-pressed={!cards} onClick={() => pickView('list')}><List size={16} /></button>
                    <button type="button" aria-label="卡片" title="卡片" aria-pressed={cards} onClick={() => pickView('cards')}><LayoutGrid size={16} /></button>
                </div>
                <button type="button" className={`nl-filter${board ? ' is-board' : ''}`} aria-label="分類篩選" title="分類篩選" aria-expanded={showSide} onClick={() => setShowSide(!showSide)}>
                    <SlidersHorizontal size={16} />
                </button>
            </div>
            {failed && <p role="alert" className="nl-alert">已讀標記沒有存成功，請再試一次。</p>}
            {chips.length > 0 && (
                <div className="nl-chips">
                    {chips.map(c => <button key={c.label} type="button" aria-label={`清除篩選：${c.label}`} onClick={c.off}>{c.label}<X size={13} aria-hidden="true" /></button>)}
                </div>
            )}
            <div className={`nl-split${board ? ' is-board' : ''}${showSide ? ' show-side' : ''}`}>
                <aside className="nl-side" aria-label="筆記分類">
                    <Option label="全部筆記" count={counts.total} pressed={!kind && !group && !month && !noted && !brief} onClick={clearSide} />
                    <Facet title="筆記類型" options={kindOptions} value={kind} onChange={pickKind} />
                    <Facet title="筆記狀態" options={notedOptions} value={noted} onChange={pick(setNoted)} />
                    <Facet title="長片摘要版本" options={briefOptions} value={brief} onChange={pick(setBrief)} />
                    <Facet key={kind} title={groupLabel} options={groupOptions} value={group} onChange={pick(setGroup)} />
                    <Facet title="月份" options={monthOptions} value={month} onChange={pick(setMonth)} />
                    {sideFooter}
                </aside>
                <section className="nl-main" aria-label="筆記清單">
                    {!sorted.length ? (
                        <div className="nl-empty" role="status">
                            <p>找不到符合的筆記，換個關鍵字或分類試試。</p>
                            <button type="button" onClick={clear}>清除所有條件</button>
                        </div>
                    ) : board ? (
                        <div className="nl-board">
                            {kindOptions.filter(k => k.count).map(k => (
                                <section key={k.key} className="nl-col" aria-label={k.label}>
                                    <header>
                                        <h2>{k.label}</h2><span>{sorted.filter(r => r.category?.key === k.key).length}</span>
                                        <button type="button" aria-label={`看全部${k.label}`} onClick={() => { pickKind(k.key); window.scrollTo(0, 0); }}>看全部</button>
                                    </header>
                                    <ul>{sorted.filter(r => r.category?.key === k.key).slice(0, PREVIEW).map(r => <NoteCard key={r.key || r.href} row={r} {...marks(r)} />)}</ul>
                                </section>
                            ))}
                        </div>
                    ) : (
                        <>
                            <ul className={cards ? 'nl-grid' : 'nl-list'}>
                                {sorted.slice(0, limit).map(r => cards
                                    ? <NoteCard key={r.key || r.href} row={r} {...marks(r)} />
                                    : <NoteRow key={r.key || r.href} row={r} showKind={Boolean(kinds) && !kind} onTicker={onTicker} {...marks(r)} />)}
                            </ul>
                            {sorted.length > limit && (
                                <button type="button" onClick={() => setLimit(n => n + PAGE)} className="nl-next">
                                    再顯示 {Math.min(PAGE, sorted.length - limit)} 篇（還有 {sorted.length - limit} 篇）
                                </button>
                            )}
                        </>
                    )}
                </section>
            </div>
        </div>
    );
}
