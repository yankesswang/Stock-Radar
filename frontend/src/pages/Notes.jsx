import { useState } from 'react';
import { useQueries } from '@tanstack/react-query';
import { Link } from 'wouter';
import { ChevronRight, Headphones, MonitorPlay, NotebookText, Search } from 'lucide-react';
import api from '../lib/apiClient';
import { parseDigest, slugOf, sourceOf } from '../components/notes/digest';
import { LibraryHead, NoteGrid } from '../components/notes/NoteLibrary';

const categories = [
    {
        path: '/finance-digest', label: '投資筆記', icon: NotebookText, endpoint: '/api/finance-digest/recent?days=3650&include_unnoted=true',
        describe: n => ({
            href: n.has_note === false && n.url
                ? n.url
                : n.vault_id
                    ? `/finance-digest?vault=${encodeURIComponent(n.vault_id)}`
                    : `/finance-digest?date=${n.date}&note=${encodeURIComponent(slugOf(n))}`,
            external: n.has_note === false && Boolean(n.url),
            hasNote: n.has_note !== false,
            source: sourceOf(n), cover: n.cover_url, title: n.title,
            summary: n.tldr ? parseDigest(`## TL;DR\n${n.tldr}`).tldr.lead : '',
        }),
    },
    {
        path: '/video-notes', label: '影片筆記', icon: MonitorPlay, endpoint: '/api/video-notes',
        describe: n => ({
            href: n.has_note === false ? (n.url || `https://www.youtube.com/watch?v=${n.video_id}`) : `/video-notes/${n.video_id}`,
            external: n.has_note === false,
            hasNote: n.has_note !== false,
            cover: `https://i.ytimg.com/vi/${n.video_id}/mqdefault.jpg`,
        }),
    },
    {
        path: '/podcast-notes', label: 'Podcast 筆記', icon: Headphones, endpoint: '/api/podcast-notes',
        describe: n => ({
            href: n.has_note === false && n.url ? n.url : `/podcast-notes/${n.episode_id}`,
            external: n.has_note === false && Boolean(n.url),
            hasNote: n.has_note !== false,
            cover: n.artwork,
        }),
    },
];

async function fetchNotes(category, signal) {
    const { data } = await api.get(category.endpoint, { signal });
    return data.items.map(n => {
        const note = { category, topic: n.sector || n.topic?.split(" / ").pop(), tickers: n.tickers, source: n.channel, date: n.date, summary: n.summary,
            title: n.title?.replace(/^\d{4}-\d{2}-\d{2}\s+[^｜]*｜/, ''), ...category.describe(n) };
        note.summary = note.summary?.replace(/\*\*/g, '');
        note.search = [note.title, note.summary, note.source, n.topic, n.sector, ...(n.tickers || [])].join(' ').toLowerCase();
        return { ...note, group: note.source };
    }).sort(byDate);
}

const byDate = (a, b) => (b.date || '').localeCompare(a.date || '');

function Thumbnail({ src, source, icon: Icon }) {
    const [failed, setFailed] = useState(false);
    return src && !failed
        ? <img src={src} alt="" referrerPolicy="no-referrer" loading="lazy" onError={() => setFailed(true)} />
        : <span className="flex flex-col items-center gap-2 text-sm font-semibold"><Icon size={22} />{source}</span>;
}

export default function Notes() {
    const [search, setSearch] = useState('');
    const [filter, setFilter] = useState('');
    const [limit, setLimit] = useState(12);
    const words = search.toLowerCase().split(/\s+/).filter(Boolean);
    const results = useQueries({ queries: categories.map(category => ({
        queryKey: ['notes', category.endpoint],
        queryFn: ({ signal }) => fetchNotes(category, signal),
    })) });
    const groups = results.map(({ data = [] }) => data.filter(n => words.every(w => n.search.includes(w))));
    const all = groups.flat().sort(byDate);
    // 首頁先放三類各自最新一篇（優先有筆記的），其餘按日期排列。
    const latest = groups.map(group => group.find(n => n.hasNote !== false) || group[0]).filter(Boolean);
    const rows = filter ? all.filter(n => n.category.path === filter)
        : [...latest, ...all.filter(n => !latest.includes(n))];
    const cards = rows.slice(0, limit).map(n => ({
        ...n, cover: <Thumbnail src={n.cover} source={n.source} icon={n.category.icon} />,
    }));
    const loading = results.some(r => r.isPending);

    return (
        <div className="container notes-home">
            <LibraryHead title="筆記庫" count={loading ? undefined : rows.length}>
                <label className="relative w-full sm:w-96">
                    <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-muted)]" />
                    <input type="search" aria-label="搜尋全部筆記" placeholder="搜尋標題、摘要、來源或股票代號"
                        className="w-full rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] py-2.5 pr-3 text-sm"
                        style={{ paddingLeft: '2.5rem' }} value={search} onChange={e => { setSearch(e.target.value); setLimit(12); }} />
                </label>
            </LibraryHead>
            <div className="library-bar">
                <div role="group" aria-label="篩選筆記類別">
                    {[{ label: '全部', path: '' }, ...categories].map(({ label, path, icon: Icon }, i) =>
                        <button key={path} aria-pressed={filter === path} onClick={() => { setFilter(path); setLimit(12); }}>
                            {Icon && <Icon size={15} />}{label}<span>{i ? groups[i-1].length : all.length}</span>
                        </button>)}
                </div>
                <Link href={filter || '/video-notes?view=stocks'}>
                    {filter ? '開啟' + categories.find(c => c.path === filter).label + '專區' : '影片個股價位'}<ChevronRight size={15} />
                </Link>
            </div>
            {results.map((result, i) => result.isError &&
                <button key={categories[i].path} className="mb-4 text-sm underline" onClick={() => result.refetch()}>
                    {categories[i].label}讀取失敗，重新載入
                </button>)}
            {loading && <p role="status" className="py-3 text-sm">載入筆記中…</p>}
            <NoteGrid rows={cards} />
            {!rows.length && !loading && <p className="py-8 text-center" role="status">沒有符合的筆記。</p>}
            {rows.length > limit && <button className="w-full py-5 text-sm text-[var(--accent-cyan-text)]"
                onClick={() => setLimit(n => n + 12)}>顯示更多（還有 {rows.length - limit} 篇）</button>}
        </div>
    );
}
