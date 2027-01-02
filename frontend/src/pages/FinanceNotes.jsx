import { Fragment, useEffect, useMemo, useState } from 'react';
import { useSearch } from 'wouter';
import { ExternalLink } from 'lucide-react';
import axios from '../lib/apiClient';
import Markdown from '../components/Markdown';
import { annotate } from '../components/notes/annotations';
import NoteInsight, { ParagraphInsight } from '../components/NoteInsight';
import NotePrice from '../components/NotePrice';
import { TradeBoard } from '../components/TradeData';
import NoteCover from '../components/notes/NoteCover';
import { financeReadKey } from '../components/notes/noteReads';
import NoteLibrary, { LibraryHead } from '../components/notes/NoteLibrary';
import NoteReader, { ChapterCard, NoteCard, NoteChip, TldrCard } from '../components/notes/NoteReader';
import { parseDigest, priceChapter, slugOf, sourceOf } from '../components/notes/digest';

// 投資筆記 —— finance digest（Substack 電子報 → 整理筆記）的全文閱讀頁。
//
// 戰情室只把這份資料當溯源：個股小視窗給的是截斷的 TL;DR。要讀全文只有這裡。
//   /finance-digest                       筆記庫
//   /finance-digest?date=…&note=<slug>    一篇筆記；只有 date 就開那天的第一篇
// 財經影片的筆記是另一個獨立的區塊（pages/VideoNotes.jsx），兩邊共用 components/notes 的版型。

const API = '/api/finance-digest';
const LINK = 'text-[var(--accent-cyan-text)] hover:underline';

const Message = ({ children, alert }) => (
    <p role={alert ? 'alert' : 'status'} className={`card py-12 text-center ${alert ? 'text-[var(--accent-danger)]' : 'text-[var(--text-muted)]'}`}>{children}</p>
);

function Library() {
    const [items, setItems] = useState(null);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
        axios.get(`${API}/recent?days=3650&include_unnoted=true`).then(r => setItems(r.data.items || [])).catch(() => setFailed(true));
    }, []);
    const rows = useMemo(() => (items || []).map(n => {
        const source = sourceOf(n);
        const unnoted = n.has_note === false && Boolean(n.url);
        const href = unnoted
            ? n.url
            : n.vault_id
                ? `/finance-digest?vault=${encodeURIComponent(n.vault_id)}`
                : `/finance-digest?date=${n.date}&note=${encodeURIComponent(slugOf(n))}`;
        return {
            key: n.vault_id ? `vault:${n.vault_id}` : `${n.date}:${n.url || n.title}`,
            href,
            external: unnoted,
            hasNote: n.has_note !== false,
            title: n.title,
            summary: n.tldr ? parseDigest(`## TL;DR\n${n.tldr}`).tldr.lead.replace(/\*\*/g, '') : '',
            cover: <NoteCover src={n.cover_url} fallback={n.source_cover_url} name={source} />,
            readKey: financeReadKey(n),
            group: source,
            topic: n.sector,
            tickers: n.tickers,
            date: n.date,
        };
    }), [items]);
    return (
        <div className="space-y-5">
            <LibraryHead title="投資筆記" count={items?.length} />
            {!items ? <Message alert={failed}>{failed ? '筆記讀取失敗，請確認後端有在執行。' : '載入中…'}</Message>
                : !items.length ? <Message>還沒有任何筆記。</Message>
                    : <NoteLibrary rows={rows} groupLabel="來源" placeholder="搜尋標題、關鍵字、來源或股票代號" />}
        </div>
    );
}

function DigestNote({ item, date }) {
    // 讀回筆記失敗時 content 會是空的，退回只顯示 TL;DR
    const note = useMemo(() => parseDigest(item.content || `## TL;DR\n${item.tldr || ''}`), [item]);
    const { tickers = [], check } = item;
    const source = note.source || sourceOf(item);
    const written = note.date || check?.note_date || date;
    const { lead, extras } = note.tldr;
    const { parts, appendix } = useMemo(() => annotate(note.chapters, check), [note, check]);
    const summary = <TldrCard tickers={tickers} lead={lead} extras={extras} />;
    const checked = check?.generated_at && new Date(check.generated_at).toLocaleDateString('zh-TW');
    const priceAt = priceChapter(note.chapters);
    const price = tickers.length > 0 && <NotePrice tickers={tickers} noteDate={written} check={check} />;
    const sections = [
        (lead || extras.length > 0) && { id: 'tldr', label: '核心摘要', body: () => note.chapters.length ? (
            <details className="pt-4">
                <summary className="cursor-pointer text-sm font-semibold text-[var(--accent-cyan-text)]">筆記摘要</summary>
                {summary}
            </details>
        ) : summary },
        ...note.chapters.map((c, i) => ({
            id: `ch-${i + 1}`, label: c.title, chapter: true,
            body: () => (
                <ChapterCard number={i + 1} title={c.title} tickers={tickers}>
                    <TradeBoard tickers={priceAt === i ? tickers : []} since={written}>
                    {parts[i].map(({ text, notes }, j) => (
                        <Fragment key={j}>
                            <Markdown tickers={tickers}>{text}</Markdown>
                            {notes.map(data => <ParagraphInsight key={data.ticker} data={data} date={checked} />)}
                        </Fragment>
                    ))}
                    </TradeBoard>
                    {price && priceAt === i && <div id="price" className="mt-5 min-w-0">{price}</div>}
                </ChapterCard>
            ),
        })),
        { id: 'insight', label: '其他補充與查證資料', body: () => (
            <NoteCard flush title="其他補充與查證資料">
                {checked && <p className="px-5 text-[13px] text-[var(--color-muted)] sm:px-7">Stock-Radar 查證，{checked}</p>}
                <NoteInsight check={appendix} />
            </NoteCard>
        ) },
        price && priceAt < 0 && { id: 'price', label: '股價走勢', body: () => price },
    ].filter(Boolean);
    return (
        <NoteReader readKey={financeReadKey(item)}
            back={{ href: '/finance-digest', label: '投資筆記' }} crumb={source} title={item.title} subtitle={item.sector} sections={sections}
            cover={item.cover_url && <img src={item.cover_url} alt="" referrerPolicy="no-referrer" onError={e => { e.currentTarget.hidden = true; }} />}
            meta={<>
                <span>{note.chapters.length} 個章節</span><span>{written}</span>
                {item.url && <a href={item.url} target="_blank" rel="noreferrer" className={`inline-flex items-center gap-1 ${LINK}`}>看原文 <ExternalLink size={13} aria-hidden="true" /></a>}
            </>}
            chips={tickers.map(t => <NoteChip key={t} href={`/stock/${t}`}>{t}</NoteChip>)}
        />
    );
}

function OneNote({ date, slug }) {
    const [state, setState] = useState({});
    useEffect(() => {
        let stale = false;
        axios.get(`${API}/${encodeURIComponent(date)}`).then(r => { if (!stale) setState({ items: r.data.items || [] }); })
            .catch(() => { if (!stale) setState({ failed: true }); });
        return () => { stale = true; };
    }, [date]);
    const item = slug ? state.items?.find(n => slugOf(n) === slug) : state.items?.[0];
    if (item) return <DigestNote item={item} date={date} />;
    return state.failed || state.items ? <Message alert>找不到這篇筆記。</Message> : <Message>載入中…</Message>;
}

function OneVaultNote({ vaultId }) {
    const [state, setState] = useState({});
    useEffect(() => {
        let stale = false;
        axios.get(`${API}/vault/${encodeURIComponent(vaultId)}`).then(r => { if (!stale) setState({ item: r.data }); })
            .catch(() => { if (!stale) setState({ failed: true }); });
        return () => { stale = true; };
    }, [vaultId]);
    if (state.item) return <DigestNote item={state.item} date={state.item.date || ''} />;
    return state.failed ? <Message alert>找不到這篇筆記。</Message> : <Message>載入中…</Message>;
}

export default function FinanceNotes() {
    const query = new URLSearchParams(useSearch() || '');
    const vaultId = query.get('vault');
    const date = query.get('date');
    const slug = query.get('note');
    return (
        <div className="container py-6 lg:py-8">
            {vaultId ? <OneVaultNote key={vaultId} vaultId={vaultId} />
                : date ? <OneNote key={`${date}:${slug}`} date={date} slug={slug} /> : <Library />}
        </div>
    );
}
