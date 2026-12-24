import { useMemo, useState } from 'react';
import { useQueries } from '@tanstack/react-query';
import { Link, useLocation, useSearch } from 'wouter';
import { ChevronRight, Headphones, MonitorPlay, NotebookText, Search } from 'lucide-react';
import api from '../lib/apiClient';
import { parseDigest, slugOf, sourceOf } from '../components/notes/digest';
import NoteLibrary, { LibraryHead } from '../components/notes/NoteLibrary';

const categories = [
    {
        key: 'finance', groupLabel: '來源', label: '投資筆記', icon: NotebookText, endpoint: '/api/finance-digest/recent?days=3650&include_unnoted=true',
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
        key: 'video', groupLabel: '頻道', label: '影片筆記', icon: MonitorPlay, endpoint: '/api/video-notes',
        describe: n => ({
            href: n.has_note === false ? (n.url || `https://www.youtube.com/watch?v=${n.video_id}`) : `/video-notes/${n.video_id}`,
            external: n.has_note === false,
            hasNote: n.has_note !== false,
            cover: `https://i.ytimg.com/vi/${n.video_id}/mqdefault.jpg`,
        }),
    },
    {
        key: 'podcast', groupLabel: '節目', label: 'Podcast 筆記', icon: Headphones, endpoint: '/api/podcast-notes',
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
        const note = {
            category,
            topic: n.sector || n.topic?.split(' / ').pop(),
            tickers: n.tickers,
            source: n.channel,
            date: n.date,
            summary: n.summary,
            title: n.title?.replace(/^\d{4}-\d{2}-\d{2}\s+[^｜]*｜/, ''),
            ...category.describe(n),
        };
        note.summary = note.summary?.replace(/\*\*/g, '');
        note.search = [note.title, note.summary, note.source, n.topic, n.sector, ...(n.tickers || [])].join(' ').toLowerCase();
        return { ...note, group: note.source, key: `${category.key}:${note.href}:${note.date}` };
    }).sort(byDate);
}

const byDate = (a, b) => (b.date || '').localeCompare(a.date || '') || Number(b.hasNote !== false) - Number(a.hasNote !== false);

function Thumbnail({ src, source, icon: Icon }) {
    const [failed, setFailed] = useState(false);
    return src && !failed
        ? <img src={src} alt="" referrerPolicy="no-referrer" loading="lazy" onError={() => setFailed(true)} />
        : <span className="flex flex-col items-center gap-2 text-sm font-semibold"><Icon size={22} />{source}</span>;
}

export default function Notes() {
    const [, navigate] = useLocation();
    const rawType = new URLSearchParams(useSearch() || '').get('type') || '';
    const activeCat = categories.find(c => c.key === rawType) || null;
    const filter = activeCat?.key || '';
    const [search, setSearch] = useState('');

    const results = useQueries({
        queries: categories.map(category => ({
            queryKey: ['notes', category.endpoint],
            queryFn: ({ signal }) => fetchNotes(category, signal),
        })),
    });

    const words = search.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const matchedCounts = results.map(({ data = [] }) =>
        words.length ? data.filter(n => words.every(w => n.search.includes(w))).length : data.length
    );
    const totalCount = matchedCounts.reduce((a, b) => a + b, 0);

    const activeRows = useMemo(() => {
        const list = activeCat
            ? (results[categories.indexOf(activeCat)]?.data || [])
            : results.flatMap(r => r.data || []).sort(byDate);
        return list.map(n => ({
            ...n,
            cover: <Thumbnail src={n.cover} source={n.source} icon={n.category.icon} />,
        }));
    }, [activeCat, results]);

    const loading = results.some(r => r.isPending);
    const switchType = (key) => navigate(key ? `/notes?type=${key}` : '/notes');

    return (
        <div className="container notes-home">
            <LibraryHead title="筆記庫" count={loading ? undefined : (activeCat ? matchedCounts[categories.indexOf(activeCat)] : totalCount)}>
                <label className="relative w-full sm:w-96">
                    <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-muted)]" />
                    <input type="search" aria-label="搜尋全部筆記" placeholder="搜尋標題、摘要、來源或股票代號"
                        className="w-full rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-surface)] py-2.5 pr-3 text-sm"
                        style={{ paddingLeft: '2.5rem' }} value={search} onChange={e => setSearch(e.target.value)} />
                </label>
            </LibraryHead>
            <div className="library-bar">
                <div role="group" aria-label="篩選筆記類別">
                    {[{ label: '全部', key: '' }, ...categories].map(({ label, key, icon: Icon }, i) => (
                        <button key={key} type="button" aria-pressed={filter === key} onClick={() => switchType(key)}>
                            {Icon && <Icon size={15} />}{label}<span>{i ? matchedCounts[i - 1] : totalCount}</span>
                        </button>
                    ))}
                </div>
                {(!activeCat || activeCat.key === 'video') && (
                    <Link href="/video-notes?view=stocks">
                        個股價位<ChevronRight size={15} />
                    </Link>
                )}
            </div>
            {results.map((result, i) => result.isError && (
                <button key={categories[i].key} type="button" className="mb-4 mr-4 text-sm underline" onClick={() => result.refetch()}>
                    {categories[i].label}讀取失敗，重新載入
                </button>
            ))}
            {loading && activeRows.length === 0 ? (
                <p role="status" className="py-3 text-sm">載入筆記中…</p>
            ) : (
                <NoteLibrary
                    key={filter || 'all'}
                    rows={activeRows}
                    groupLabel={activeCat?.groupLabel || '來源'}
                    placeholder="搜尋標題、摘要、來源或股票代號"
                    externalQuery={search}
                    showGroups={Boolean(activeCat)}
                />
            )}
        </div>
    );
}
