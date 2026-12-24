import { useEffect, useMemo, useState } from 'react';
import { Link } from 'wouter';
import { ArrowRight, Headphones, MonitorPlay, NotebookText } from 'lucide-react';
import axios from '../lib/apiClient';
import { parseDigest, slugOf, sourceOf } from './notes/digest';

const shortTitle = (title) => (title || '').replace(/^\d{4}-\d{2}-\d{2}\s+[^｜]*｜/, '');

const TONE = {
    偏多: 'var(--color-positive)',
    偏空: 'var(--color-negative)',
    觀望: 'var(--accent-amber-text)',
    中性: 'var(--color-muted)',
};

const KIND_META = {
    digest:  { label: '投資筆記', icon: NotebookText, color: 'var(--accent-cyan-text)' },
    podcast: { label: 'Podcast',  icon: Headphones,   color: 'var(--accent-purple)' },
    video:   { label: '影片筆記', icon: MonitorPlay,  color: 'var(--accent-amber-text)' },
};

/**
 * 個股相關筆記與 Podcast —— 把提及此標的的「投資筆記」、「Podcast 筆記」與「影片筆記」
 * 集中在個股頁，點選直接跳到對應筆記全文。
 */
export default function StockRelatedNotesPanel({ ticker }) {
    const [tab, setTab] = useState('all');
    const [state, setState] = useState({ loading: true, digest: [], podcast: [], video: [], videoLevels: null });

    useEffect(() => {
        if (!ticker) return;
        let stale = false;
        setTab('all');
        setState({ loading: true, digest: [], podcast: [], video: [], videoLevels: null });
        const upper = ticker.toUpperCase();
        Promise.allSettled([
            axios.get(`/api/finance-digest/by-ticker?tickers=${encodeURIComponent(upper)}&days=3650&include_vault=true`),
            axios.get(`/api/podcast-notes/stocks/${encodeURIComponent(upper)}`),
            axios.get(`/api/video-notes/stocks/${encodeURIComponent(upper)}`),
        ]).then(([digRes, podRes, vidRes]) => {
            if (stale) return;
            const digest = digRes.status === 'fulfilled' ? (digRes.value.data?.items?.[upper] || []) : [];
            const podcast = podRes.status === 'fulfilled' ? (podRes.value.data?.mentions || []) : [];
            const video = vidRes.status === 'fulfilled' ? (vidRes.value.data?.mentions || []) : [];
            const videoLevels = vidRes.status === 'fulfilled' ? (vidRes.value.data?.levels || null) : null;
            setState({ loading: false, digest, podcast, video, videoLevels });
        });
        return () => { stale = true; };
    }, [ticker]);

    const rows = useMemo(() => {
        const list = [
            ...state.digest.map((n, i) => ({
                key: n.vault_id ? `digest:vault:${n.vault_id}` : `digest:${n.date}:${n.url || n.title}:${i}`,
                kind: 'digest',
                date: n.date || '',
                source: sourceOf(n),
                title: n.title || '未命名筆記',
                href: n.vault_id
                    ? `/finance-digest?vault=${encodeURIComponent(n.vault_id)}`
                    : `/finance-digest?date=${encodeURIComponent(n.date)}&note=${encodeURIComponent(slugOf(n))}`,
                summary: parseDigest(`## TL;DR\n${n.tldr || ''}`).tldr.lead.replace(/\*\*/g, ''),
                badge: n.sector || null,
            })),
            ...state.podcast.map((m) => ({
                key: `podcast:${m.episode_id}`,
                kind: 'podcast',
                date: m.date || '',
                source: m.channel || 'Podcast',
                title: shortTitle(m.title),
                href: `/podcast-notes/${encodeURIComponent(m.episode_id)}`,
                summary: m.call?.理由 || m.points?.[0]?.text || (m.summary || '').replace(/\*\*/g, ''),
                stance: m.call?.看法 || null,
                action: m.call?.做法 || null,
            })),
            ...state.video.map((m) => ({
                key: `video:${m.video_id}`,
                kind: 'video',
                date: m.date || '',
                source: m.channel || '影片',
                title: shortTitle(m.title),
                href: `/video-notes/${encodeURIComponent(m.video_id)}`,
                summary: m.points?.[0]?.text || '',
            })),
        ];
        return list.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
    }, [state]);

    const visible = useMemo(() => (tab === 'all' ? rows : rows.filter(r => r.kind === tab)), [rows, tab]);

    const tabs = [
        { key: 'all',     label: '全部',     count: rows.length },
        { key: 'digest',  label: '投資筆記', count: state.digest.length },
        { key: 'podcast', label: 'Podcast',  count: state.podcast.length },
        { key: 'video',   label: '影片筆記', count: state.video.length },
    ];

    return (
        <section id="related-notes" className="card !p-6 scroll-mt-20" aria-label="相關投資筆記與 Podcast">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2.5">
                    <h3 className="flex items-center gap-2 text-base font-semibold text-[var(--text-secondary)]">
                        <NotebookText size={16} className="text-[var(--accent-cyan)]" />
                        相關筆記與 Podcast
                    </h3>
                    {state.videoLevels && (
                        <Link
                            href={`/video-notes/stock/${encodeURIComponent(ticker.toUpperCase())}`}
                            className="inline-flex items-center gap-1 rounded-full border border-[var(--glass-border)] bg-white/5 px-2.5 py-0.5 text-xs text-[var(--accent-cyan-text)] hover:border-[var(--accent-cyan)]"
                        >
                            影片支撐壓力 <ArrowRight size={11} aria-hidden="true" />
                        </Link>
                    )}
                </div>

                {!state.loading && rows.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="筆記來源篩選">
                        {tabs.filter(t => t.key === 'all' || t.count > 0).map(t => {
                            const active = tab === t.key;
                            return (
                                <button
                                    key={t.key}
                                    type="button"
                                    role="tab"
                                    aria-selected={active}
                                    onClick={() => setTab(t.key)}
                                    className={`rounded-lg px-2.5 py-1 text-xs font-medium transition-colors ${
                                        active
                                            ? 'bg-[var(--color-accent-soft)] text-[var(--accent-cyan-text)]'
                                            : 'bg-white/5 text-[var(--text-muted)] hover:bg-white/10 hover:text-[var(--text-secondary)]'
                                    }`}
                                >
                                    {t.label} <span className="ml-0.5 tabular-nums opacity-75">{t.count}</span>
                                </button>
                            );
                        })}
                    </div>
                )}
            </div>

            {state.loading ? (
                <div className="flex justify-center py-8">
                    <div className="h-5 w-5 animate-spin rounded-full border-2 border-[var(--accent-cyan)] border-t-transparent" />
                </div>
            ) : visible.length === 0 ? (
                <p className="py-3 text-sm text-[var(--text-muted)]">
                    目前沒有提及 {ticker.toUpperCase()} 的投資筆記、Podcast 或影片筆記。
                </p>
            ) : (
                <ul className="divide-y divide-[var(--glass-border)]">
                    {visible.map(item => {
                        const meta = KIND_META[item.kind];
                        const Icon = meta.icon;
                        return (
                            <li key={item.key}>
                                <Link
                                    href={item.href}
                                    className="group -mx-2 flex items-start gap-3 rounded-lg px-2 py-3 transition-colors hover:bg-white/[0.03]"
                                >
                                    <div className="min-w-0 flex-1">
                                        <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
                                            <span
                                                className="inline-flex items-center gap-1 font-semibold"
                                                style={{ color: meta.color }}
                                            >
                                                <Icon size={12} aria-hidden="true" />
                                                {meta.label}
                                            </span>
                                            {item.source && <span>· {item.source}</span>}
                                            {item.date && <span className="tabular-nums">· {item.date}</span>}
                                            {item.stance && (
                                                <span
                                                    className="rounded-full border px-2 py-0.2 text-[11px] font-semibold"
                                                    style={{ color: TONE[item.stance] || 'var(--text-muted)', borderColor: 'currentColor' }}
                                                >
                                                    {item.stance}
                                                </span>
                                            )}
                                            {item.badge && (
                                                <span className="rounded bg-white/5 px-1.5 py-0.5 text-[11px] text-[var(--text-muted)]">
                                                    {item.badge}
                                                </span>
                                            )}
                                        </div>
                                        <p className="text-sm font-medium leading-snug text-[var(--text-primary)] transition-colors group-hover:text-[var(--accent-cyan-text)]">
                                            {item.title}
                                        </p>
                                        {item.action && (
                                            <p className="mt-1 text-xs font-medium text-[var(--text-secondary)]">
                                                做法：{item.action}
                                            </p>
                                        )}
                                        {item.summary && (
                                            <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-[var(--text-muted)]">
                                                {item.summary}
                                            </p>
                                        )}
                                    </div>
                                    <ArrowRight size={14} className="mt-1 shrink-0 text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100" />
                                </Link>
                            </li>
                        );
                    })}
                </ul>
            )}
        </section>
    );
}
