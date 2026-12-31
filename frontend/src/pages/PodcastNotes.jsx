import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CalendarClock, Check, ChevronDown, ChevronUp, Copy, ExternalLink, FileText, Headphones, Lightbulb, Play, Search, ShieldAlert, Table2 } from 'lucide-react';
import axios from '../lib/apiClient';
import Markdown from '../components/Markdown';
import NotePrice from '../components/NotePrice';
import { podcastReadKey } from '../components/notes/noteReads';
import NoteLibrary, { LibraryHead } from '../components/notes/NoteLibrary';
import BriefCard from '../components/notes/BriefCard';
import NoteReader, { ChapterCard, NoteCard, NoteChip } from '../components/notes/NoteReader';

// Podcast 筆記 —— 財經 Podcast（股癌、曼報、財報狗等）比照視野環球財經投資模板整理的筆記。
// 內容由 digital_KOL 的 pipeline 寫進 data/podcast-notes，這裡只負責呈現。
//
//   /podcast-notes             筆記庫（依節目篩選）
//   /podcast-notes/:episode    一集 Podcast 筆記全文

const API = '/api/podcast-notes';
const shortTitle = (title) => (title || '').replace(/^\d{4}-\d{2}-\d{2}\s+[^｜]*｜/, '');
const LINK = 'text-[var(--accent-cyan)] hover:underline';

function Rows({ rows }) {
    const columns = Object.keys(rows[0]).filter(c => rows.some(r => r[c]));
    return (
        <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
                <thead>
                    <tr className="text-left text-[13px] text-[var(--color-muted)]">
                        {columns.map(c => <th key={c} className="whitespace-nowrap border-b border-[var(--color-rule)] py-2 pr-4 font-semibold">{c}</th>)}
                    </tr>
                </thead>
                <tbody>
                    {rows.map((r, i) => (
                        <tr key={i} className="border-b border-[var(--color-rule)] last:border-0">
                            {columns.map(c => <td key={c} className="min-w-[5rem] py-2.5 pr-4 align-top leading-relaxed tabular-nums">{r[c] || '—'}</td>)}
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

function Cover({ name, src }) {
    const [failedSrc, setFailedSrc] = useState(null);
    if (src && src !== failedSrc) {
        return <img src={src} alt="" loading="lazy" referrerPolicy="no-referrer"
            className="h-full w-full object-cover" onError={() => setFailedSrc(src)} />;
    }
    return (
        <span className="grid h-full w-full place-items-center bg-[var(--color-accent-soft)] px-1.5 text-center text-[11px] font-bold leading-tight text-[var(--accent-cyan-text)]">
            <span className="inline-flex flex-col items-center gap-1">
                <Headphones size={16} aria-hidden="true" />
                <span className="line-clamp-2">{name || 'Podcast'}</span>
            </span>
        </span>
    );
}

function formatDuration(sec) {
    const n = Number(sec);
    if (!n || !Number.isFinite(n)) return '';
    const h = Math.floor(n / 3600);
    const m = Math.floor((n % 3600) / 60);
    return h > 0 ? `${h} 小時 ${m} 分` : `${m} 分鐘`;
}

const STAMP_RE = /^\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*(.*)$/;

function toSeconds(stamp) {
    if (!stamp) return null;
    const parts = String(stamp).trim().split(':').map(Number);
    if (!parts.length || parts.some(Number.isNaN)) return null;
    return parts.reduce((acc, n) => acc * 60 + n, 0);
}

function parseTranscriptLines(text) {
    if (!text) return [];
    const out = [];
    let lastSec = null;
    for (const raw of text.split('\n')) {
        if (!raw.trim()) continue;
        const m = STAMP_RE.exec(raw);
        if (m) {
            const sec = toSeconds(m[1]);
            lastSec = sec;
            out.push({ stamp: `[${m[1]}]`, sec, text: m[2] });
        } else {
            out.push({ stamp: '', sec: lastSec, text: raw });
        }
    }
    return out;
}

function useTranscript(episodeId) {
    const [state, setState] = useState({ id: null, loading: false, text: null, failed: false });
    const ensure = useCallback(() => {
        setState(prev => {
            if (prev.id === episodeId && (prev.loading || prev.text !== null)) return prev;
            axios.get(`${API}/${encodeURIComponent(episodeId)}/transcript`)
                .then(r => setState({ id: episodeId, loading: false, text: r.data?.transcript || '', failed: false }))
                .catch(() => setState({ id: episodeId, loading: false, text: null, failed: true }));
            return { id: episodeId, loading: true, text: null, failed: false };
        });
    }, [episodeId]);
    const active = state.id === episodeId ? state : { loading: false, text: null, failed: false };
    const parsed = useMemo(() => parseTranscriptLines(active.text), [active.text]);
    return { ...active, parsed, ensure };
}

function ChapterTranscript({ startTime, endTime, startSec, endSec, transcript, onSeek }) {
    const slice = useMemo(() => {
        if (!transcript.parsed.length || startSec == null) return [];
        return transcript.parsed.filter(line => line.sec != null && line.sec >= startSec && line.sec < endSec);
    }, [transcript.parsed, startSec, endSec]);

    const rangeLabel = endTime ? `${startTime} – ${endTime}` : `${startTime} – 結尾`;

    return (
        <div className="mt-4 rounded-xl border border-[var(--color-rule)] bg-[var(--color-paper-2)] p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--accent-cyan-text)]">
                    <FileText size={13} aria-hidden="true" />
                    逐字稿區間：{rangeLabel}
                    {slice.length > 0 && <span className="font-normal text-[var(--color-muted)]">（{slice.length} 段）</span>}
                </span>
                {onSeek && startSec != null && (
                    <button
                        type="button"
                        onClick={() => onSeek(startSec)}
                        className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--color-rule)] bg-[var(--color-paper)] px-2.5 py-1 text-xs text-[var(--text-secondary)] hover:border-[var(--accent-cyan)] hover:text-[var(--accent-cyan-text)]"
                    >
                        <Play size={11} fill="currentColor" aria-hidden="true" />從 {startTime} 播放音訊
                    </button>
                )}
            </div>
            {transcript.loading ? (
                <p className="py-3 text-xs text-[var(--color-muted)]">載入逐字稿中…</p>
            ) : transcript.failed ? (
                <p className="py-2 text-xs text-[var(--accent-danger)]">這集目前沒有可讀取的逐字稿。</p>
            ) : slice.length === 0 ? (
                <p className="py-2 text-xs text-[var(--color-muted)]">這個時間區間（{rangeLabel}）沒有對應的逐字稿內容。</p>
            ) : (
                <div className="max-h-72 space-y-2 overflow-y-auto pr-1 text-[13.5px] leading-relaxed">
                    {slice.map((line, idx) => (
                        <p key={idx} className="flex gap-2.5">
                            {line.stamp && <span className="shrink-0 font-mono text-xs leading-6 text-[var(--color-muted)] tabular-nums">{line.stamp}</span>}
                            <span className="min-w-0 flex-1 whitespace-pre-wrap">{line.text}</span>
                        </p>
                    ))}
                </div>
            )}
        </div>
    );
}

function TranscriptCard({ transcript, open, setOpen }) {
    const { ensure } = transcript;
    const [query, setQuery] = useState('');
    const [copied, setCopied] = useState(false);

    useEffect(() => {
        if (open) ensure();     // 只在展開時抓；失敗不會自己重抓，收合再展開才重試
    }, [open, ensure]);

    const filtered = useMemo(() => {
        const q = query.trim().toLowerCase();
        if (!q) return transcript.parsed;
        return transcript.parsed.filter(l => l.text.toLowerCase().includes(q) || l.stamp.toLowerCase().includes(q));
    }, [transcript.parsed, query]);

    const copyAll = () => {
        if (!transcript.text || !navigator.clipboard) return;
        navigator.clipboard.writeText(transcript.text).then(() => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1800);
        }).catch(() => {});
    };

    return (
        <NoteCard title="完整逐字稿" icon={FileText}>
            <div className="flex flex-wrap items-center justify-between gap-2">
                <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => setOpen(v => !v)}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--color-rule)] bg-[var(--color-paper-2)] px-3 py-1.5 text-sm font-medium text-[var(--text-primary)] hover:border-[var(--accent-cyan)]"
                >
                    {open ? <ChevronUp size={15} aria-hidden="true" /> : <ChevronDown size={15} aria-hidden="true" />}
                    {open ? '收合逐字稿' : '展開完整逐字稿'}
                    {transcript.text && <span className="ml-1 text-xs text-[var(--color-muted)] tabular-nums">({transcript.text.length.toLocaleString()} 字)</span>}
                </button>
                {open && transcript.text && (
                    <div className="flex flex-wrap items-center gap-2">
                        <label className="relative flex items-center">
                            <Search size={14} className="pointer-events-none absolute left-2.5 text-[var(--color-muted)]" aria-hidden="true" />
                            <input
                                type="search"
                                value={query}
                                onChange={e => setQuery(e.target.value)}
                                placeholder="搜尋逐字稿關鍵字"
                                className="w-48 rounded-lg border border-[var(--color-rule)] bg-[var(--color-paper)] py-1 pl-8 pr-2.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--color-muted)] focus:border-[var(--accent-cyan)] focus:outline-none sm:w-56"
                            />
                        </label>
                        <button
                            type="button"
                            onClick={copyAll}
                            className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--color-rule)] bg-[var(--color-paper-2)] px-2.5 py-1 text-xs text-[var(--text-secondary)] hover:border-[var(--accent-cyan)]"
                        >
                            {copied ? <Check size={13} className="text-[var(--color-positive)]" /> : <Copy size={13} />}
                            {copied ? '已複製' : '複製全文'}
                        </button>
                    </div>
                )}
            </div>

            {open && (
                <div className="mt-4">
                    {transcript.loading ? (
                        <p className="py-6 text-center text-sm text-[var(--color-muted)]">載入逐字稿中…</p>
                    ) : transcript.failed ? (
                        <p className="py-4 text-sm text-[var(--accent-danger)]">這集目前沒有可讀取的逐字稿。</p>
                    ) : filtered.length === 0 ? (
                        <p className="py-4 text-sm text-[var(--color-muted)]">找不到包含「{query}」的段落。</p>
                    ) : (
                        <>
                            {query.trim() && (
                                <p className="mb-2 text-xs text-[var(--color-muted)]">
                                    符合 {filtered.length} / {transcript.parsed.length} 段
                                </p>
                            )}
                            <div className="max-h-[65vh] space-y-2 overflow-y-auto rounded-xl border border-[var(--color-rule)] bg-[var(--color-paper-2)] p-4 text-[14px] leading-relaxed">
                                {filtered.map((line, i) => (
                                    <p key={i} className="flex gap-3">
                                        {line.stamp && <span className="shrink-0 font-mono text-xs leading-6 text-[var(--color-muted)] tabular-nums">{line.stamp}</span>}
                                        <span className="min-w-0 flex-1 whitespace-pre-wrap">{line.text}</span>
                                    </p>
                                ))}
                            </div>
                        </>
                    )}
                </div>
            )}
        </NoteCard>
    );
}

function PodcastNote({ note }) {
    const { sections = [], tickers = [] } = note;
    const missing = note.number_check?.missing || [];
    const transcript = useTranscript(note.episode_id);
    const [openChapters, setOpenChapters] = useState({});
    const [transcriptOpen, setTranscriptOpen] = useState(false);
    const audioRef = useRef(null);

    const toggleChapterTranscript = useCallback((idx) => {
        transcript.ensure();
        setOpenChapters(prev => ({ ...prev, [idx]: !prev[idx] }));
    }, [transcript]);

    // 逐字稿在頁尾，全文載入前頁面不夠長、捲不到定位，所以等內容出來再對齊一次
    const [jumps, setJumps] = useState(0);
    const showTranscript = () => { setTranscriptOpen(true); setJumps(n => n + 1); };
    useEffect(() => {
        if (jumps) document.getElementById('transcript')?.scrollIntoView({ behavior: 'instant' });
    }, [jumps, transcript.text]);

    const seekAudio = useCallback((sec) => {
        const el = audioRef.current;
        if (!el) return;
        el.currentTime = sec;
        el.play().catch(() => {});
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, []);

    const starts = useMemo(() => sections.map(s => toSeconds(s.start_time)), [sections]);
    const bullets = (list) => <Markdown tickers={tickers}>{list.map(x => `- ${x}`).join('\n')}</Markdown>;

    const chapters = sections.map((s, i) => {
        const startSec = starts[i];
        const nextStarts = starts.filter(t => t != null && startSec != null && t > startSec);
        const endSec = nextStarts.length ? Math.min(...nextStarts) : Infinity;
        const endIdx = endSec < Infinity ? starts.findIndex(t => t === endSec) : -1;
        const endTime = endIdx >= 0 ? sections[endIdx]?.start_time : null;
        const isOpen = Boolean(openChapters[i]);
        return {
            id: `ch-${i + 1}`, label: s.title, time: s.start_time, chapter: true,
            body: (skim) => {
                const points = (s.content_points || []).map(p => (/^\s*[-*]\s/.test(p) ? p : `- ${p}`)).join('\n');
                const bodyNode = (!skim && points) || isOpen ? (
                    <>
                        {!skim && points && <Markdown tickers={tickers}>{points}</Markdown>}
                        {isOpen && (
                            <ChapterTranscript
                                startTime={s.start_time}
                                endTime={endTime}
                                startSec={startSec}
                                endSec={endSec}
                                transcript={transcript}
                                onSeek={note.audio_url ? seekAudio : null}
                            />
                        )}
                    </>
                ) : null;
                return (
                    <ChapterCard
                        number={i + 1}
                        title={s.title}
                        badge={s.importance === '快訊' && '快訊'}
                        time={s.start_time}
                        onTimeClick={s.start_time ? () => toggleChapterTranscript(i) : undefined}
                        timeActive={isOpen}
                        timeLabel={isOpen ? `收合 ${s.start_time} 逐字稿` : `查看 ${s.start_time} 區間逐字稿`}
                        lead={s.summary}
                        takeaway={s.takeaway}
                        tickers={tickers}
                    >
                        {bodyNode}
                    </ChapterCard>
                );
            },
        };
    });

    const all = [
        { id: 'tldr', label: '30 秒看懂', body: () => <BriefCard note={note} stockHref={t => `/stock/${t}`} /> },
        note.audio_url && {
            id: 'audio', label: '收聽本集音訊', body: () => (
                <NoteCard title="收聽本集" icon={Headphones}>
                    <div className="flex flex-wrap items-center gap-3">
                        <audio ref={audioRef} controls preload="none" src={note.audio_url} className="h-10 w-full max-w-lg" aria-label={`播放 ${shortTitle(note.title)}`} />
                        {note.source_title && <p className="text-xs text-[var(--color-muted)]">原始集名：{note.source_title}</p>}
                    </div>
                </NoteCard>
            ),
        },
        tickers.length > 0 && {
            id: 'price', label: '股價走勢', body: () => <NotePrice tickers={tickers} noteDate={note.date} />,
        },
        note.levels?.length > 0 && { id: 'levels', label: '關鍵價位', body: () => <NoteCard title="關鍵價位" icon={Table2}><Rows rows={note.levels} /></NoteCard> },
        note.watch?.length > 0 && { id: 'watch', label: '接下來看什麼', body: () => <NoteCard title="接下來看什麼" icon={CalendarClock}><Rows rows={note.watch} /></NoteCard> },
        ...chapters,
        note.key_insights?.length > 0 && { id: 'insights', label: '關鍵洞見', body: () => <NoteCard title="關鍵洞見" icon={Lightbulb}>{bullets(note.key_insights)}</NoteCard> },
        (note.risks?.length > 0 || missing.length > 0) && {
            id: 'risks', label: '風險與限制', body: () => (
                <NoteCard title="風險與限制" icon={ShieldAlert}>
                    {note.risks?.length > 0 && bullets(note.risks)}
                    {missing.length > 0 && <p className="mt-4 text-sm text-[var(--accent-amber-text)]">這些數字在逐字稿裡找不到，引用前請回節目確認：{missing.map(m => `${m.位置} ${m.數字}`).join('、')}</p>}
                </NoteCard>
            ),
        },
        note.data_table?.length > 0 && { id: 'data', label: '資料與指標', body: () => <NoteCard title="資料與指標" icon={Table2}><Rows rows={note.data_table} /></NoteCard> },
        { id: 'transcript', label: '完整逐字稿', onJump: showTranscript, body: () => <TranscriptCard transcript={transcript} open={transcriptOpen} setOpen={setTranscriptOpen} /> },
    ].filter(Boolean);

    const dur = formatDuration(note.duration_sec);

    return (
        <NoteReader readKey={podcastReadKey(note.episode_id)}
            back={{ href: '/podcast-notes', label: 'Podcast 筆記' }}
            crumb={note.channel}
            title={shortTitle(note.title)}
            subtitle={note.topic}
            sections={all}
            cover={<span className="block aspect-square h-32 w-32 overflow-hidden rounded-lg"><Cover name={note.channel} src={note.artwork} /></span>}
            meta={<>
                <span>{sections.length} 個章節</span>
                {dur && <span>{dur}</span>}
                <span>{note.date}</span>
                {note.url && <a href={note.url} target="_blank" rel="noreferrer" className={`inline-flex items-center gap-1 ${LINK}`}>節目來源 <ExternalLink size={13} aria-hidden="true" /></a>}
                <button type="button" onClick={showTranscript} className={`inline-flex cursor-pointer items-center gap-1 ${LINK}`}><FileText size={13} aria-hidden="true" />看逐字稿</button>
            </>}
            chips={[
                ...(note.tags || []).filter(t => !tickers.includes(t)).map(t => <NoteChip key={t}>{t}</NoteChip>),
                ...tickers.map(t => <NoteChip key={t} href={`/stock/${t}`}>{t}</NoteChip>),
            ]}
        />
    );
}

const Message = ({ children, alert }) => (
    <p role={alert ? 'alert' : 'status'} className={`card py-12 text-center ${alert ? 'text-[var(--accent-danger)]' : 'text-[var(--text-muted)]'}`}>{children}</p>
);

function useApi(url) {
    const [state, setState] = useState({});
    useEffect(() => {
        let stale = false;
        axios.get(url).then(r => { if (!stale) setState({ url, data: r.data }); })
            .catch(() => { if (!stale) setState({ url, failed: true }); });
        return () => { stale = true; };
    }, [url]);
    return state.url === url ? state : {};
}

function OneEpisode({ episode }) {
    const { data, failed } = useApi(`${API}/${encodeURIComponent(episode)}`);
    return data ? <PodcastNote note={data} /> : <Message alert={failed}>{failed ? '找不到這集 Podcast 筆記。' : '載入中…'}</Message>;
}

function Library() {
    const { data, failed } = useApi(API);
    const rows = useMemo(() => (data?.items || []).map(n => {
        const unnoted = n.has_note === false && Boolean(n.url);
        return {
            key: n.episode_id,
            href: unnoted ? n.url : `/podcast-notes/${n.episode_id}`,
            external: unnoted,
            hasNote: n.has_note !== false,
            title: shortTitle(n.title),
            summary: (n.summary || '').replace(/\*\*/g, ''),
            cover: <Cover name={n.channel} src={n.artwork} />,
            brief: n.brief_version,
            readKey: podcastReadKey(n.episode_id),
            group: n.channel,
            topic: n.topic?.split(' / ').slice(1).join('、') || n.topic,
            tickers: n.tickers,
            date: n.date,
        };
    }), [data]);
    return (
        <div className="space-y-5">
            <LibraryHead title="Podcast 筆記" count={data?.items.length} />
            {!data ? <Message alert={failed}>{failed ? 'Podcast 筆記讀取失敗，請確認後端有在執行。' : '載入中…'}</Message>
                : !data.items.length ? <Message>還沒有任何 Podcast 筆記。</Message>
                    : <NoteLibrary rows={rows} groupLabel="節目" placeholder="搜尋標題、關鍵字、節目或股票代號" />}
        </div>
    );
}

export default function PodcastNotes({ params }) {
    const { episode } = params || {};
    return (
        <div className="container py-6 lg:py-8">
            {episode ? <OneEpisode key={episode} episode={episode} /> : <Library />}
        </div>
    );
}
