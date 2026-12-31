import { useEffect, useRef, useState } from 'react';
import { Link } from 'wouter';
import { ArrowLeft, ChevronDown, ChevronLeft, ChevronRight, FileText, List, Play, X } from 'lucide-react';
import Markdown from '../Markdown';
import { Segmented } from './NoteLibrary';
import ReadToggle from './ReadToggle';
import Highlighter from './Highlighter';
import { useNoteReads } from './noteReads';

// 桌機右側固定目錄，窄螢幕改為可收合目錄。


const SIZES = { s: '15px', m: '16.5px', l: '18.5px' };
const load = (key, allowed, fallback) => {
    try { const v = localStorage.getItem(key); return allowed.includes(v) ? v : fallback; } catch { return fallback; }
};
const save = (key, value) => { try { localStorage.setItem(key, value); } catch { /* 無痕模式存不了就算了 */ } };

/** sections：[{ id, label, time?, chapter?, onJump?, body: (skim) => node }]，沒有內容的不要放進來。onJump：從目錄點進來時先做的事（例如展開） */
export default function NoteReader({ back, crumb, cover, coverNote, meta, title, subtitle, chips, sections, readKey }) {
    const { ready, reads, failed, toggle } = useNoteReads();
    const [size, setSize] = useState(() => load('note-size', Object.keys(SIZES), 'm'));
    const [active, setActive] = useState(sections[0]?.id);
    const progress = useRef(null);
    const mobileIndex = useRef(null);
    const article = useRef(null);
    useEffect(() => { window.scrollTo({ top: 0, behavior: 'instant' }); }, [title]);
    const ids = sections.map(s => s.id).join('|');

    // 目錄跟著捲動：目前讀到的是最後一個頂端已經過了導覽列的段落
    useEffect(() => {
        let frame = 0;
        const spy = () => {
            frame = 0;
            const distance = document.documentElement.scrollHeight - window.innerHeight;
            if (progress.current) progress.current.value = distance > 0 ? window.scrollY / distance : 1;
            const passed = ids.split('|').filter(id => (document.getElementById(id)?.getBoundingClientRect().top ?? Infinity) < 160);
            setActive(passed[passed.length - 1] || ids.split('|')[0]);
        };
        const onScroll = () => { frame ||= requestAnimationFrame(spy); };
        spy();
        const observer = new ResizeObserver(onScroll);
        observer.observe(document.body);
        window.addEventListener('scroll', onScroll, { passive: true });
        return () => { observer.disconnect(); window.removeEventListener('scroll', onScroll); cancelAnimationFrame(frame); };
    }, [ids]);

    const jump = (id) => {
        if (mobileIndex.current) mobileIndex.current.open = false;
        const target = document.getElementById(id);
        const folded = target?.querySelector('details.note-fold');
        if (folded) folded.open = true;     // 從目錄點進收合的段落，就是要看內容
        target?.scrollIntoView({
            behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
        });
    };
    const item = (s) => (
        <li key={s.id}>
            <button type="button" aria-current={s.id === active ? 'location' : undefined} onClick={() => { s.onJump?.(); jump(s.id); }}
                className={`flex w-full items-baseline gap-2 whitespace-normal rounded-r-md border-l-2 px-3 py-1.5 text-left text-[13px] leading-snug ${s.id === active
                    ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)] font-semibold' : 'border-transparent hover:bg-[var(--color-paper-2)]'}`}>
                {s.time && <span className="shrink-0 font-mono text-[12px] text-[var(--color-muted)]">{s.time}</span>}
                <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{s.label}</span>
            </button>
        </li>
    );
    const first = sections.findIndex(s => s.chapter);
    const chapters = sections.filter(s => s.chapter).length;
    const toc = (
        <ul className="space-y-0.5">
            {sections.flatMap((s, i) => (i === first
                ? [<li key="chapters" className="px-3 pb-1 pt-2.5 text-[12px] font-semibold text-[var(--color-muted)]">章節導覽（{chapters}）</li>, item(s)] : [item(s)]))}
        </ul>
    );

    return (
        <div className="note-reader" style={{ '--note-size': SIZES[size] }}>
            <div className="reader-tools">
                <div className="flex min-w-0 items-center gap-3 text-sm">
                    <Link href="/notes" className="inline-flex shrink-0 items-center gap-1.5"><ArrowLeft size={15} />筆記總覽</Link>
                    <ChevronRight size={13} aria-hidden="true" />
                    <Link href={back.href} className="font-semibold">{back.label}</Link>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    {failed && <span role="alert" className="text-sm text-[var(--accent-danger-text)]">沒有存成功</span>}
                    {ready && readKey && <ReadToggle label read={reads.has(readKey)} onToggle={() => toggle(readKey)} />}
                    <Segmented label="字級" value={size} onChange={v => { setSize(v); save('note-size', v); }}
                        options={[{ key: 's', label: <span className="text-[12px]">A</span>, name: '小字' }, { key: 'm', label: <span className="text-[15px]">A</span>, name: '標準' },
                            { key: 'l', label: <span className="text-[18px]">A</span>, name: '大字' }]} />
                </div>
            </div>

            <div className="reading-layout">
                <aside>
                    {(cover || coverNote) && <div className="reader-cover">
                        {cover}
                        {coverNote && <div className="pt-2 text-sm">{coverNote}</div>}
                    </div>}
                    <nav aria-label="筆記目錄" className="reader-index">
                        <h2 className="flex items-center gap-2 text-sm font-semibold"><List size={16} /> 本文目錄</h2>
                        <progress ref={progress} max="1" aria-label="閱讀進度" />
                        {toc}
                    </nav>
                    <details ref={mobileIndex} className="rounded-[var(--radius-card)] border border-[var(--color-rule)] bg-[var(--color-surface)] lg:hidden">
                        <summary className="min-h-[2.75rem] cursor-pointer px-4 py-3 text-sm font-semibold">目錄導覽</summary>
                        <nav aria-label="筆記目錄" className="px-2 pb-3">{toc}</nav>
                    </details>
                </aside>

                <article ref={article} className="min-w-0">
                    <header className="reader-heading">
                        <div className="reader-byline"><strong>{crumb}</strong>{meta}</div>
                        <h1>{title}</h1>
                        <div className="reader-topics">
                            {subtitle && <span>{subtitle}</span>}
                            {chips}
                        </div>
                    </header>
                    {sections.map(s => <section key={s.id} id={s.id} aria-label={s.label} className="note-anchor">{s.body(false)}</section>)}
                </article>
            </div>
            {readKey && <Highlighter key={readKey} noteKey={readKey} article={article} />}
        </div>
    );
}

export const NoteChip = ({ href, children }) => {
    const look = 'rounded-md bg-[var(--color-paper-3)] px-2.5 py-1 text-[13px]';
    return href ? <Link href={href} className={`${look} font-mono font-semibold hover:underline`}>{children}</Link> : <span className={look}>{children}</span>;
};

// collapsed：預設收合，點標題才展開
export function NoteCard({ title, icon: Icon, flush, collapsed, children }) {
    const shell = 'overflow-hidden rounded-2xl border border-[var(--color-rule)] bg-[var(--color-surface)]';
    if (collapsed) return (
        <details className={`note-fold group ${shell}`}>
            <summary className="flex cursor-pointer list-none items-center gap-2 px-5 py-5 hover:bg-[var(--color-paper-2)] sm:px-7 [&::-webkit-details-marker]:hidden">
                {Icon && <Icon size={17} aria-hidden="true" className="shrink-0 text-[var(--accent-cyan)]" />}
                <h2 className="min-w-0 flex-1 text-lg font-bold">{title}</h2>
                <ChevronDown size={18} aria-hidden="true" className="shrink-0 text-[var(--color-muted)] transition-transform group-open:rotate-180" />
            </summary>
            <div className="px-5 pb-5 pt-1 sm:px-7 sm:pb-7">{children}</div>
        </details>
    );
    return (
        <div className={shell}>
            {title && <h2 className="flex items-center gap-2 px-5 pt-5 text-lg font-bold sm:px-7 sm:pt-6">{Icon && <Icon size={17} aria-hidden="true" className="text-[var(--accent-cyan)]" />}{title}</h2>}
            <div className={flush ? 'pt-4' : 'px-5 py-5 sm:px-7 sm:pb-7'}>{children}</div>
        </div>
    );
}

// 核心摘要：一句主張、編號重點、其餘欄位各一條
export function TldrCard({ lead, points = [], extras = [], tickers }) {
    return (
        <div className="reader-summary">
            <h2 className="text-sm font-bold text-[var(--accent-cyan-text)]">核心摘要</h2>
            {lead && <div className="note-lead"><Markdown tickers={tickers}>{lead}</Markdown></div>}
            {points.length > 0 && (
                <ol className="space-y-3.5 border-t border-[var(--color-rule)] pt-5">
                    {points.map((p, i) => (
                        <li key={i} className="flex gap-4">
                            <span aria-hidden="true" className="note-number">{String(i + 1).padStart(2, '0')}</span>
                            <div className="note-mark min-w-0"><Markdown tickers={tickers}>{p}</Markdown></div>
                        </li>
                    ))}
                </ol>
            )}
            {extras.map(([label, text]) => (
                <div key={label} className="reader-detail">
                    <h3 className="mb-1 text-[13px] font-bold text-[var(--accent-cyan-text)]">{label}</h3>
                    <Markdown tickers={tickers}>{text}</Markdown>
                </div>
            ))}
        </div>
    );
}

export function ChapterCard({ number, title, badge, time, timeHref, onTimeClick, timeActive, timeLabel, lead, takeaway, tickers, children }) {
    return (
        <div className="reader-chapter">
            <header className="flex items-start justify-between gap-3">
                <h2 className="flex min-w-0 items-start gap-3 text-xl font-bold leading-snug">
                    <span aria-hidden="true" className="note-number mt-1 rounded bg-[var(--color-accent-soft)] px-2 py-0.5">{String(number).padStart(2, '0')}</span>
                    <span>{title}{badge && <span className="ml-2 inline-block rounded bg-[var(--color-paper-3)] px-2 py-0.5 align-middle text-[12px] font-medium text-[var(--color-muted)]">{badge}</span>}</span>
                </h2>
                {time && (
                    onTimeClick ? (
                        <button
                            type="button"
                            onClick={onTimeClick}
                            aria-expanded={Boolean(timeActive)}
                            aria-label={timeLabel || `查看 ${time} 區間逐字稿`}
                            className={`inline-flex min-h-[2rem] shrink-0 cursor-pointer items-center gap-1.5 rounded-full border px-3 font-mono text-[13px] transition-colors ${
                                timeActive
                                    ? 'border-[var(--accent-cyan)] bg-[var(--color-accent-soft)] text-[var(--accent-cyan-text)]'
                                    : 'border-[var(--color-rule)] bg-[var(--color-paper-3)] hover:border-[var(--accent-cyan)] hover:text-[var(--accent-cyan-text)]'
                            }`}
                        >
                            <FileText size={12} aria-hidden="true" />{time}<span className="font-sans">逐字稿</span>
                        </button>
                    ) : (
                        <a href={timeHref} target="_blank" rel="noreferrer" aria-label={`從 ${time} 開始看影片`}
                            className="inline-flex min-h-[2rem] shrink-0 items-center gap-1.5 rounded-full border border-[var(--color-rule)] bg-[var(--color-paper-3)] px-3 font-mono text-[13px]">
                            <Play size={11} fill="currentColor" aria-hidden="true" />{time}
                        </a>
                    )
                )}
            </header>
            {lead && <div className="mt-4 border-l-[3px] border-[var(--color-accent)] pl-4 font-medium"><Markdown tickers={tickers}>{lead}</Markdown></div>}
            {children && <div className="mt-5 border-t border-[var(--color-rule)] pt-5">{children}</div>}
            {takeaway && (
                <div className="mt-5 rounded-xl bg-[var(--color-paper-2)] px-4 py-3.5 sm:px-5"><Markdown tickers={tickers}>{`**重點結論**：${takeaway.replace(/^(?:\*{0,2}(?:所以呢|重點結論)\*{0,2}\s*[：:]\s*)+/, '')}`}</Markdown></div>
            )}
        </div>
    );
}

// 圖說：看圖重點＋本章解讀，格式同 digital_KOL 的筆記頁。早期筆記只有一句圖說，照原樣顯示
function Reading({ image }) {
    const { observations: points = [], explanation, caption } = image;
    if (!points.length || !explanation) return <p className="text-[14px] leading-relaxed">{caption}</p>;
    const label = 'mb-1 text-[13px] font-semibold text-[var(--accent-cyan-text)]';
    return (
        <div className="space-y-3 text-[14px] leading-relaxed">
            <div>
                <p className={label}>看圖重點</p>
                <ul className="list-disc space-y-1 pl-5">{points.map((point, i) => <li key={i}>{point}</li>)}</ul>
            </div>
            <div className="rounded-lg bg-[var(--color-surface)] px-3 py-2.5">
                <p className={label}>本章解讀</p>
                <p>{explanation}</p>
            </div>
        </div>
    );
}

// 圖表牆：點圖放大，方向鍵換張；有 embed 的可以在頁內播放那一段。
// images：{ src, caption, time?, href?, embed?, observations?, explanation? }
export function Gallery({ images, columns = 3 }) {
    const box = useRef(null);
    const [at, setAt] = useState(null);
    const [playing, setPlaying] = useState(false);
    const open = (i, play) => { setAt(i); setPlaying(play); box.current?.showModal(); };
    const step = (d) => setAt(i => (i + d + images.length) % images.length);
    const shown = at == null ? null : images[at];
    const round = 'grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--color-surface)] text-[var(--color-ink)]';
    return (
        <>
            <ul className={`grid gap-4 ${images.length > 1 ? 'sm:grid-cols-2' : ''} ${columns === 3 && images.length > 2 ? 'xl:grid-cols-3' : ''}`}>
                {images.map((image, i) => (
                    <li key={image.src} className={`min-w-0 space-y-3 ${image.embed ? 'rounded-xl border border-[var(--color-rule)] bg-[var(--color-paper-2)] p-4' : ''}`}>
                        {image.embed && (
                            <button type="button" onClick={() => open(i, true)} className="flex min-h-[2rem] items-center gap-2 text-[13px] font-semibold text-[var(--accent-cyan-text)] hover:underline">
                                <Play size={13} fill="currentColor" aria-hidden="true" /><span className="font-mono tabular-nums">{image.time}</span>播放原片
                            </button>
                        )}
                        <button type="button" onClick={() => open(i, false)} aria-label={`放大：${image.caption}`} className="block w-full cursor-zoom-in">
                            <img src={image.src} alt={image.caption} loading="lazy" className={image.embed ? 'w-full rounded-lg object-contain' : 'aspect-video w-full rounded-xl border border-[var(--color-rule)] object-cover'} />
                        </button>
                        <Reading image={image} />
                    </li>
                ))}
            </ul>
            <dialog ref={box} aria-label={playing ? '播放原片' : '放大圖片'} onClose={() => setAt(null)} onClick={e => { if (e.target === box.current) box.current.close(); }}
                onKeyDown={e => { if (e.key === 'ArrowRight') step(1); if (e.key === 'ArrowLeft') step(-1); }}
                className="note-lightbox m-auto w-[min(96vw,80rem)] bg-transparent p-0">
                {shown && (
                    <div className="space-y-3">
                        {playing && shown.embed
                            ? <iframe key={shown.embed} src={shown.embed} title={`原片 ${shown.time}`} allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowFullScreen
                                referrerPolicy="strict-origin-when-cross-origin" className="aspect-video max-h-[70dvh] w-full rounded-xl border-0 bg-black" />
                            : <img src={shown.src} alt={shown.caption} className="max-h-[70dvh] w-full rounded-xl object-contain" />}
                        <div className="flex items-center justify-between gap-3">
                            {images.length > 1 && <button type="button" onClick={() => step(-1)} aria-label="上一張" className={round}><ChevronLeft size={20} /></button>}
                            <p className="flex min-w-0 flex-1 flex-wrap items-center justify-center gap-x-5 text-[15px] text-white">
                                {shown.embed ? <>
                                    <button type="button" onClick={() => setPlaying(!playing)} className="min-h-[2.75rem] hover:underline">{playing ? '看截圖' : `播放 ${shown.time}`}</button>
                                    <a href={shown.href} target="_blank" rel="noreferrer" className="hover:underline">在 YouTube 開啟</a>
                                </> : shown.caption}
                            </p>
                            {images.length > 1 && <button type="button" onClick={() => step(1)} aria-label="下一張" className={round}><ChevronRight size={20} /></button>}
                            <button type="button" onClick={() => box.current.close()} aria-label="關閉" className={round}><X size={20} /></button>
                        </div>
                        {shown.embed && <div className="rounded-xl bg-[var(--color-paper-2)] p-4 text-[var(--color-ink)]"><Reading image={shown} /></div>}
                    </div>
                )}
            </dialog>
        </>
    );
}
