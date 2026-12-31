import { useEffect, useMemo, useState } from 'react';
import { Link, useLocation, useSearch } from 'wouter';
import { CalendarClock, ExternalLink, Images, Lightbulb, ShieldAlert, Table2 } from 'lucide-react';
import axios from '../lib/apiClient';
import Markdown from '../components/Markdown';
import NotePrice from '../components/NotePrice';
import { videoReadKey } from '../components/notes/noteReads';
import NoteLibrary, { LibraryHead, Segmented } from '../components/notes/NoteLibrary';
import BriefCard from '../components/notes/BriefCard';
import { VideoCover } from '../components/notes/NoteCover';
import NoteReader, { ChapterCard, Gallery, NoteCard, NoteChip } from '../components/notes/NoteReader';
import { bandName, confirmedBands, GRADES } from '../components/priceBands';

// 影片筆記 —— 財經 YouTube 影片的整理結果，和電子報（/finance-digest）是兩個獨立的區塊。
// 內容由 digital_KOL 的 pipeline 寫進 data/video-notes，這裡只負責呈現。
//
//   /video-notes                 筆記庫（依頻道篩選），可切到「個股價位」
//   /video-notes?view=stocks     影片作者畫的支撐壓力，一檔一張卡
//   /video-notes/stock/:ticker   一檔股票：價位圖＋每支影片怎麼說它
//   /video-notes/:video          一篇筆記全文

const API = '/api/video-notes';
// 標題的「日期 頻道｜」是檔名用的，頁面上另外有頻道和日期
const shortTitle = (title) => title.replace(/^\d{4}-\d{2}-\d{2}\s+[^｜]*｜/, '');
const LINK = 'text-[var(--accent-cyan)] hover:underline';

// 沒有任何一列填寫的欄位不顯示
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

const seconds = (stamp) => stamp.split(':').reduce((total, part) => total * 60 + Number(part), 0);

function VideoNote({ note }) {
    const { sections = [], tickers } = note;
    const at = (s) => `${note.url}&t=${s}s`;
    const picture = (image) => ({ src: `${API}/${note.video_id}/images/${image.file}`, caption: image.caption, time: image.time, href: at(image.seconds),
        observations: image.observations, explanation: image.explanation, embed: `https://www.youtube-nocookie.com/embed/${note.video_id}?start=${image.seconds}&autoplay=1&playsinline=1` });
    const charts = sections.flatMap(s => s.images || []).map(picture);
    const drawn = note.chart_levels || [];
    const priced = [...new Set([...drawn.map(s => s.symbol), ...(tickers || [])])];
    const missing = note.number_check?.missing || [];
    const bullets = (list) => <Markdown tickers={tickers}>{list.map(x => `- ${x}`).join('\n')}</Markdown>;

    const chapters = sections.map((s, i) => ({
        id: `ch-${i + 1}`, label: s.title, time: s.start_time, chapter: true,
        body: (skim) => {
            const points = (s.content_points || []).map(p => (/^\s*[-*]\s/.test(p) ? p : `- ${p}`)).join('\n');
            return (
                <ChapterCard number={i + 1} title={s.title} badge={s.importance === '快訊' && '快訊'} time={s.start_time}
                    timeHref={s.start_time && at(seconds(s.start_time))} lead={s.summary} takeaway={s.takeaway} tickers={tickers}>
                    {!skim && (points || s.images?.length > 0) && (
                        <div className="space-y-5">
                            {points && <Markdown tickers={tickers}>{points}</Markdown>}
                            {s.images?.length > 0 && <Gallery images={s.images.map(picture)} columns={2} />}
                        </div>
                    )}
                </ChapterCard>
            );
        },
    }));

    const all = [
        { id: 'tldr', label: '30 秒看懂', body: () => <BriefCard note={note} /> },
        priced.length > 0 && { id: 'price', label: drawn.length ? '線圖與支撐壓力' : '股價走勢', body: () => (
            <NotePrice tickers={priced} noteDate={note.date} drawn={drawn} />
        ) },
        charts.length > 0 && { id: 'charts', label: `原片畫面與解讀（${charts.length}）`, body: () => <NoteCard title={`原片畫面與解讀（${charts.length}）`} icon={Images} collapsed><Gallery images={charts} /></NoteCard> },
        note.overview && { id: 'overview', label: '一圖看懂總覽', body: () => (
            <NoteCard title="一圖看懂"><Gallery images={[{ src: `${API}/${note.video_id}/images/${note.overview}`, caption: '整支影片的重點總覽' }]} /></NoteCard>
        ) },
        note.levels?.length > 0 && { id: 'levels', label: '關鍵價位', body: () => <NoteCard title="關鍵價位" icon={Table2}><Rows rows={note.levels} /></NoteCard> },
        note.watch?.length > 0 && { id: 'watch', label: '接下來看什麼', body: () => <NoteCard title="接下來看什麼" icon={CalendarClock}><Rows rows={note.watch} /></NoteCard> },
        ...chapters,
        note.key_insights?.length > 0 && { id: 'insights', label: '關鍵洞見', body: () => <NoteCard title="關鍵洞見" icon={Lightbulb}>{bullets(note.key_insights)}</NoteCard> },
        (note.risks?.length > 0 || missing.length > 0) && { id: 'risks', label: '風險與限制', body: () => (
            <NoteCard title="風險與限制" icon={ShieldAlert}>
                {note.risks?.length > 0 && bullets(note.risks)}
                {missing.length > 0 && <p className="mt-4 text-sm text-[var(--accent-amber-text)]">這些數字在逐字稿裡找不到，引用前請回影片確認：{missing.map(m => `${m.位置} ${m.數字}`).join('、')}</p>}
            </NoteCard>
        ) },
        note.data_table?.length > 0 && { id: 'data', label: '資料與指標', body: () => <NoteCard title="資料與指標" icon={Table2}><Rows rows={note.data_table} /></NoteCard> },
    ].filter(Boolean);

    return (
        <NoteReader readKey={videoReadKey(note.video_id)}
            back={{ href: '/video-notes', label: '影片筆記' }} crumb={note.channel} title={shortTitle(note.title)} subtitle={note.topic} sections={all}
            cover={<a href={note.url} target="_blank" rel="noreferrer" aria-label="觀看原片" className="block"><VideoCover id={note.video_id} /></a>}
            meta={<>
                <span>{sections.length} 個章節</span>{charts.length > 0 && <span>{charts.length} 張重點畫面</span>}<span>{note.date}</span>
                <a href={note.url} target="_blank" rel="noreferrer" className={`inline-flex items-center gap-1 ${LINK}`}>YouTube 原片 <ExternalLink size={13} aria-hidden="true" /></a>
            </>}
            chips={[...(note.tags || []).filter(t => !tickers?.includes(t)).map(t => <NoteChip key={t}>{t}</NoteChip>),
                ...(tickers || []).map(t => <NoteChip key={t} href={`/video-notes/stock/${t}`}>{t}</NoteChip>)]}
        />
    );
}

const Message = ({ children, alert }) => (
    <p role={alert ? 'alert' : 'status'} className={`card py-12 text-center ${alert ? 'text-[var(--accent-danger)]' : 'text-[var(--text-muted)]'}`}>{children}</p>
);

function useApi(url) {
    const [state, setState] = useState({});
    useEffect(() => {
        let stale = false;      // 快速切換時，慢回來的舊回應不能蓋掉新的
        axios.get(url).then(r => { if (!stale) setState({ url, data: r.data }); })
            .catch(() => { if (!stale) setState({ url, failed: true }); });
        return () => { stale = true; };
    }, [url]);
    return state.url === url ? state : {};
}

function OneNote({ video }) {
    const { data, failed } = useApi(`${API}/${encodeURIComponent(video)}`);
    return (
        data ? <VideoNote note={data} /> : <Message alert={failed}>{failed ? '找不到這篇影片筆記。' : '載入中…'}</Message>
    );
}

function OneStock({ ticker }) {
    const { data, failed } = useApi(`${API}/stocks/${encodeURIComponent(ticker)}`);
    if (!data) return <Message alert={failed}>{failed ? '讀取失敗，請稍後再試。' : '載入中…'}</Message>;
    const { levels, mentions } = data;
    const drawn = levels ? [levels] : [];
    const all = [
        { id: 'price', label: levels ? '線圖與支撐壓力' : '股價走勢', body: () => <NotePrice tickers={[ticker]} noteDate={levels?.date} drawn={drawn} /> },
        ...mentions.map((m, i) => ({
            id: `v-${i + 1}`, label: shortTitle(m.title), chapter: true,
            body: (skim) => (
                <ChapterCard number={i + 1} title={<Link href={`/video-notes/${m.video_id}`} className="hover:underline">{shortTitle(m.title)}</Link>} tickers={[ticker]}>
                    <p className="mb-3 text-[13px] text-[var(--color-muted)]">{m.channel}，{m.date}</p>
                    {m.points.length > 0
                        ? <Markdown tickers={[ticker]}>{m.points.map(p => (skim ? `- ${p.title}` : `- **${p.title}**：${p.text}`)).join('\n')}</Markdown>
                        : <p className="text-sm text-[var(--color-muted)]">有提到這檔，但沒有獨立的段落。</p>}
                </ChapterCard>
            ),
        })),
    ].filter(Boolean);
    return (
        <NoteReader
            back={{ href: '/video-notes?view=stocks', label: '個股價位' }} crumb={ticker} title={ticker} sections={all}
            subtitle={`${mentions.length} 支影片談過這檔`}
            cover={levels && <Link href={`/video-notes/${levels.video_id}`} className="block"><VideoCover id={levels.video_id} /></Link>}
            coverNote={levels ? <>價位取自 <Link href={`/video-notes/${levels.video_id}`} className={LINK}>{levels.channel}，{levels.date}</Link></> : '還沒有影片畫過這檔的價位'}
            meta={<>
                {levels && <span>價位來自 {levels.date} 的影片</span>}
                <Link href={`/stock/${ticker}`} className={LINK}>前往 {ticker} 個股頁</Link>
            </>}
        />
    );
}

// 離影片當時價最近的一個支撐、一個壓力；價格落在區間裡就算那一區
function nearest(stock) {
    const bands = confirmedBands(stock);
    const inside = bands.find(b => stock.price >= b.low && stock.price <= b.high);
    const below = bands.filter(b => b.high < stock.price).sort((a, b) => b.high - a.high)[0];
    const above = bands.filter(b => b.low > stock.price).sort((a, b) => a.low - b.low)[0];
    return { inside, below, above };
}

// 上方壓力、現價、下方支撐疊成一小段價格階梯，跟線圖同方向
function StockCard({ stock }) {
    const { inside, below, above } = nearest(stock);
    const row = (label, band, color) => (
        <span className="flex items-baseline justify-between gap-2">
            <span style={{ color }}>{label}</span>
            <span className="tabular-nums">{band ? <>{bandName(band)} <span className="text-[var(--text-muted)]">{GRADES[band.strength]}</span></> : '—'}</span>
        </span>
    );
    return (
        <Link href={`/video-notes/stock/${stock.symbol}`} className="card card-flat block h-full !p-4 text-[13px]">
            <span className="mb-2.5 flex items-baseline justify-between gap-2">
                <b className="font-mono text-[17px]">{stock.symbol}</b>
                <span className="text-[12px] text-[var(--text-muted)]">{stock.videos} 支影片</span>
            </span>
            <span className="block space-y-1.5">
                {row('上方壓力', above, 'var(--color-negative)')}
                <span className="flex items-baseline justify-between gap-2 border-y border-[var(--color-rule)] py-1.5 font-semibold">
                    <span>影片當時價</span><span className="tabular-nums">{stock.price}</span>
                </span>
                {row('下方支撐', below, 'var(--color-positive)')}
            </span>
            <span className="mt-2.5 block text-[12px] text-[var(--text-muted)]">
                {inside ? `當時就在${inside.side === 'support' ? '支撐' : '壓力'}區 ${bandName(inside)}（${GRADES[inside.strength]}）` : '當時不在任何一區裡'}，{stock.date.slice(5).replace('-', '/')} 的影片
            </span>
        </Link>
    );
}

const VIEWS = [{ key: 'notes', label: '筆記' }, { key: 'stocks', label: '個股價位' }];

function Stocks() {
    const { data, failed } = useApi(`${API}/stocks`);
    if (!data) return <Message alert={failed}>{failed ? '價位讀取失敗，請稍後再試。' : '載入中…'}</Message>;
    if (!data.items.length) return <Message>還沒有影片畫過支撐壓力。</Message>;
    return (
        <div className="space-y-5">
            <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{data.items.map(s => <li key={s.symbol}><StockCard stock={s} /></li>)}</ul>
        </div>
    );
}

function Home() {
    const [, navigate] = useLocation();
    const view = new URLSearchParams(useSearch() || '').get('view') === 'stocks' ? 'stocks' : 'notes';
    const { data, failed } = useApi(API);
    const rows = useMemo(() => (data?.items || []).map(n => {
        const unnoted = n.has_note === false;
        return {
            key: n.video_id,
            href: unnoted ? (n.url || `https://www.youtube.com/watch?v=${n.video_id}`) : `/video-notes/${n.video_id}`,
            external: unnoted,
            hasNote: !unnoted,
            title: shortTitle(n.title),
            summary: (n.summary || '').replace(/\*\*/g, ''),
            cover: <VideoCover id={n.video_id} />,
            readKey: videoReadKey(n.video_id),
            group: n.channel,
            topic: n.topic?.split(' / ').slice(1).join('、') || n.topic,
            tickers: n.tickers,
            date: n.date,
            brief: n.brief_version,
        };
    }), [data]);
    return (
        <div className="space-y-5">
            <LibraryHead title="影片筆記" count={data?.items.length}>
                <Segmented label="檢視" options={VIEWS} value={view} onChange={v => navigate(v === 'stocks' ? '/video-notes?view=stocks' : '/video-notes')} />
            </LibraryHead>
            {view === 'stocks' ? <Stocks />
                : !data ? <Message alert={failed}>{failed ? '影片筆記讀取失敗，請確認後端有在執行。' : '載入中…'}</Message>
                    : <NoteLibrary rows={rows} groupLabel="頻道" placeholder="搜尋標題、關鍵字、頻道或股票代號" />}
        </div>
    );
}

export default function VideoNotes({ params }) {
    const { ticker, video } = params || {};
    return (
        <div className="container py-6 lg:py-8">
            {ticker ? <OneStock key={ticker} ticker={ticker.toUpperCase()} /> : video ? <OneNote key={video} video={video} /> : <Home />}
        </div>
    );
}
