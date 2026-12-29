import NoteQueue from '../components/notes/NoteQueue';
import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { Link, useLocation, useSearch } from 'wouter';
import { ChevronRight, Headphones, MonitorPlay, NotebookText } from 'lucide-react';
import api from '../lib/apiClient';
import { parseDigest, slugOf, sourceOf } from '../components/notes/digest';
import NoteCover, { VideoCover } from '../components/notes/NoteCover';
import { financeReadKey, podcastReadKey, videoReadKey } from '../components/notes/noteReads';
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
            source: sourceOf(n), cover: n.cover_url, sourceCover: n.source_cover_url, readKey: financeReadKey(n), title: n.title,
            summary: n.tldr ? parseDigest(`## TL;DR\n${n.tldr}`).tldr.lead : '',
        }),
    },
    {
        key: 'video', groupLabel: '頻道', label: '影片筆記', icon: MonitorPlay, endpoint: '/api/video-notes',
        describe: n => ({
            href: n.has_note === false ? (n.url || `https://www.youtube.com/watch?v=${n.video_id}`) : `/video-notes/${n.video_id}`,
            external: n.has_note === false,
            hasNote: n.has_note !== false,
            readKey: videoReadKey(n.video_id),
            videoId: n.video_id,
        }),
    },
    {
        key: 'podcast', groupLabel: '節目', label: 'Podcast 筆記', icon: Headphones, endpoint: '/api/podcast-notes',
        describe: n => ({
            href: n.has_note === false && n.url ? n.url : `/podcast-notes/${n.episode_id}`,
            external: n.has_note === false && Boolean(n.url),
            hasNote: n.has_note !== false,
            readKey: podcastReadKey(n.episode_id),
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
            brief: n.brief_version,
            summary: n.summary,
            title: n.title?.replace(/^\d{4}-\d{2}-\d{2}\s+[^｜]*｜/, ''),
            ...category.describe(n),
        };
        note.summary = note.summary?.replace(/\*\*/g, '');
        note.search = [note.title, note.summary, note.source, n.topic, n.sector, ...(n.tickers || [])].join(' ').toLowerCase();
        return { ...note, group: note.source, key: `${category.key}:${note.href}:${note.date}` };
    });
}

export default function Notes() {
    const [, navigate] = useLocation();
    const rawType = new URLSearchParams(useSearch() || '').get('type') || '';
    const activeCat = categories.find(c => c.key === rawType);

    const results = useQueries({
        queries: categories.map(category => ({
            queryKey: ['notes', category.endpoint],
            queryFn: ({ signal }) => fetchNotes(category, signal),
        })),
    });

    const rows = useMemo(() => results.flatMap(r => r.data || []).map(n => ({
        ...n,
        cover: n.videoId ? <VideoCover id={n.videoId} /> : <NoteCover src={n.cover} fallback={n.sourceCover} name={n.source} icon={n.category.icon} />,
    })), [results]);

    const loading = results.some(r => r.isPending);

    return (
        <div className="container notes-home">
            <LibraryHead title="筆記庫" count={loading ? undefined : rows.length} />
            <NoteQueue />
            {results.map((result, i) => result.isError && (
                <button key={categories[i].key} type="button" className="mb-4 mr-4 text-sm underline" onClick={() => result.refetch()}>
                    {categories[i].label}讀取失敗，重新載入
                </button>
            ))}
            {loading && rows.length === 0 ? (
                <p role="status" className="py-3 text-sm">載入筆記中…</p>
            ) : (
                <NoteLibrary
                    rows={rows}
                    kinds={categories}
                    kind={activeCat?.key || ''}
                    onKind={key => navigate(key ? `/notes?type=${key}` : '/notes')}
                    groupLabel={activeCat?.groupLabel || '來源'}
                    placeholder="搜尋標題、摘要、來源或股票代號"
                    sideFooter={(
                        <Link href="/video-notes?view=stocks" className="nl-side-link">
                            影片提到的個股價位<ChevronRight size={15} aria-hidden="true" />
                        </Link>
                    )}
                />
            )}
        </div>
    );
}
