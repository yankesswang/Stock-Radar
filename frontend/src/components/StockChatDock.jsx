import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'wouter';
import axios from '../lib/apiClient';
import {
    MessageSquare, Send, History, Plus, Star, Trash2, X, AlertTriangle,
    Database, ScrollText, Target, Globe2, Layers, ArrowRight, GripVertical,
    SlidersHorizontal, Check, Clock3, Info, ChevronLeft, RotateCcw,
} from 'lucide-react';
import Markdown from './Markdown';

// 投資問答的懸浮面板（貼右緣正中的圓鈕 + 側邊視窗），設計沿用 FlightClaw 的 AI 助理：
// 面板浮在頁面之上而不是插在版面裡，這樣「看著圖表／財報表格問問題」時兩邊都在，
// 不必為了問一句話把頁面捲走。
//
// 只掛一次（App.jsx），**範圍由路由決定**：
//   /stock/:ticker/*  → 這檔（個股的每個分頁都跟著帶，換股票自動重置對話）
//   其他頁            → 大盤 / 總經（指數、利率、板塊、市場新聞、我的組合曝險）
// 跨標的問答不必切頁：問句裡點名的代號後端會自己認出來一起撈（「NVDA 跟 AMD 誰便宜」）。
//
// 回答走 SSE（EventSource 只能 GET，所以問題走 query string）。每一問一答都存進
// 後端，統一在 /qa 依對話收合檢視 —— 這個面板不自己保存任何東西。

const API = '/api/stock-chat';

// ── 面板位置 ─────────────────────────────────────────────────────────────
// 預設貼右緣置中，但看圖表時它常剛好蓋住要看的那一塊 → 桌機上可以拖標題列搬走、
// 拉右下角改大小，記在 localStorage（只是個人偏好，讀不到就回預設）。
// 手機維持全螢幕，不吃這組設定。雙擊標題列回到預設位置。
const LAYOUT_KEY = 'stockchat:layout';
const MIN_W = 340, MIN_H = 360, EDGE = 8;

function loadLayout() {
    try {
        const v = JSON.parse(localStorage.getItem(LAYOUT_KEY));
        return v && [v.x, v.y, v.w, v.h].every(Number.isFinite) ? v : null;
    } catch { return null; }
}

function saveLayout(v) {
    try {
        if (v) localStorage.setItem(LAYOUT_KEY, JSON.stringify(v));
        else localStorage.removeItem(LAYOUT_KEY);
    } catch { /* 無痕模式之類，當次有效就好 */ }
}

// 視窗縮小後面板不能跑到畫面外：先收尺寸、再收位置
function clampLayout({ x, y, w, h }) {
    const vw = window.innerWidth, vh = window.innerHeight;
    w = Math.min(Math.max(w, MIN_W), vw - EDGE * 2);
    h = Math.min(Math.max(h, MIN_H), vh - EDGE * 2);
    x = Math.min(Math.max(x, EDGE), vw - w - EDGE);
    y = Math.min(Math.max(y, EDGE), vh - h - EDGE);
    return { x, y, w, h };
}

function useIsDesktop() {
    const query = '(min-width: 640px)';   // 對齊 Tailwind 的 sm:
    const [ok, setOk] = useState(() => window.matchMedia(query).matches);
    useEffect(() => {
        const mq = window.matchMedia(query);
        const on = () => setOk(mq.matches);
        mq.addEventListener('change', on);
        return () => mq.removeEventListener('change', on);
    }, []);
    return ok;
}

function tickerFromPath(path) {
    const m = /^\/stock\/([A-Za-z0-9.-]{1,12})(\/|$)/.exec(path);
    return m ? m[1].toUpperCase() : null;
}

export default function StockChatDock() {
    const [location]  = useLocation();
    const ticker      = tickerFromPath(location);          // null = 大盤 / 總經
    const scopeLabel  = ticker || '大盤';

    const [open, setOpen]           = useState(false);
    const [messages, setMessages]   = useState([]);
    const [input, setInput]         = useState('');
    const [streaming, setStreaming] = useState(false);
    const [live, setLive]           = useState('');
    const [meta, setMeta]           = useState(null);
    const [error, setError]         = useState('');
    const [sessionId, setSessionId] = useState(null);
    const [sessions, setSessions]   = useState([]);
    const [showHistory, setShowHistory] = useState(false);
    const [suggestions, setSuggestions] = useState([]);
    const [dataChips, setDataChips]     = useState([]);   // 這個範圍撈得到哪些資料
    const [pageContext, setPageContext] = useState(null);
    const [showContext, setShowContext] = useState(false);
    const [contextMode, setContextMode] = useState('auto');
    const [selectedSections, setSelectedSections] = useState([]);
    const [lastQuestion, setLastQuestion] = useState('');

    const esRef     = useRef(null);
    const bottomRef = useRef(null);
    const inputRef  = useRef(null);
    const panelRef  = useRef(null);
    const triggerRef = useRef(null);
    const gestureRef = useRef(null);   // 拖曳／縮放進行中的起點

    const isDesktop = useIsDesktop();
    const [layout, setLayout] = useState(loadLayout);   // null = 預設貼右緣置中

    useEffect(() => {
        const onResize = () => setLayout(l => (l ? clampLayout(l) : l));
        window.addEventListener('resize', onResize);
        return () => window.removeEventListener('resize', onResize);
    }, []);

    // mode = 'move'（標題列）| 'resize'（右下角）。起點用當下的實際位置，
    // 所以從預設的置中狀態第一次拖也不會跳。
    const startGesture = (mode) => (e) => {
        if (!isDesktop || e.button !== 0) return;
        if (mode === 'move' && e.target.closest('button, a, input, textarea')) return;
        const r = panelRef.current.getBoundingClientRect();
        gestureRef.current = { mode, px: e.clientX, py: e.clientY, x: r.left, y: r.top, w: r.width, h: r.height };
        e.currentTarget.setPointerCapture(e.pointerId);
        e.preventDefault();   // 連同 pointer capture，拖曳中不會順手反白頁面文字
    };

    const moveGesture = (e) => {
        const g = gestureRef.current;
        if (!g) return;
        const dx = e.clientX - g.px, dy = e.clientY - g.py;
        g.last = g.mode === 'move'
            ? clampLayout({ x: g.x + dx, y: g.y + dy, w: g.w, h: g.h })
            // 縮放時左上角不動：撞到畫面邊緣就停，不是把整個面板往回推
            : clampLayout({ x: g.x, y: g.y,
                w: Math.min(g.w + dx, window.innerWidth - g.x - EDGE),
                h: Math.min(g.h + dy, window.innerHeight - g.y - EDGE) });
        setLayout(g.last);
    };

    const endGesture = () => {
        const g = gestureRef.current;
        gestureRef.current = null;
        if (g?.last) saveLayout(g.last);   // 只點一下沒動就不寫
    };

    const resetLayout = (e) => {
        if (e.target.closest('button, a')) return;
        setLayout(null); saveLayout(null);
    };

    const floating = isDesktop && layout;
    const gestureHandlers = { onPointerMove: moveGesture, onPointerUp: endGesture, onPointerCancel: endGesture };

    const closeStream = () => { esRef.current?.close(); esRef.current = null; };

    const loadSessions = useCallback(() => {
        axios.get(`${API}/sessions`, { params: ticker ? { ticker } : {} })
            .then(r => setSessions(r.data.sessions || [])).catch(() => setSessions([]));
    }, [ticker]);

    // 換股票 = 換脈絡。上一檔的對話帶到下一檔會問出錯的答案，所以整個重置。
    useEffect(() => {
        closeStream();
        setMessages([]); setLive(''); setMeta(null); setError('');
        setSessionId(null); setInput(''); setStreaming(false); setShowHistory(false);
        setContextMode('auto'); setSelectedSections([]); setShowContext(false);
        loadSessions();
        return closeStream;
    }, [ticker, loadSessions]);

    // 子頁切換不該清掉同一檔的對話，但頁面語境要跟著更新，讓模型知道使用者
    // 正在看 DCF、財報或同業比較，而不是只知道 ticker。
    useEffect(() => {
        axios.get(`${API}/suggestions`, { params: { ...(ticker ? { ticker } : {}), page: location } })
            .then(r => {
                setSuggestions(r.data.groups || []);
                const want = ticker ? ['stock', 'market', 'theme'] : ['market', 'theme'];
                setDataChips((r.data.sections || []).filter(x => want.includes(x.scope)));
                setPageContext(r.data.page_context || null);
            })
            .catch(() => { setSuggestions([]); setDataChips([]); setPageContext(null); });
    }, [ticker, location]);

    // 個股頁的「問答」鈕、或紀錄頁的「接著問」都用這個事件打開面板
    useEffect(() => {
        const openDock = () => setOpen(true);
        window.addEventListener('stockchat:open', openDock);
        return () => window.removeEventListener('stockchat:open', openDock);
    }, []);

    useEffect(() => {
        if (open) setTimeout(() => inputRef.current?.focus(), 60);
    }, [open]);

    useEffect(() => {
        if (!open) return undefined;
        const onEscape = (event) => {
            if (event.key !== 'Escape') return;
            if (showHistory || showContext) {
                setShowHistory(false); setShowContext(false);
            } else {
                setOpen(false);
                window.requestAnimationFrame(() => triggerRef.current?.focus());
            }
        };
        document.addEventListener('keydown', onEscape);
        return () => document.removeEventListener('keydown', onEscape);
    }, [open, showHistory, showContext]);

    useEffect(() => {
        const field = inputRef.current;
        if (!field) return;
        field.style.height = 'auto';
        field.style.height = `${Math.min(field.scrollHeight, 112)}px`;
    }, [input]);

    useEffect(() => {
        bottomRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }, [messages.length, live, open]);

    const openSession = async (sid) => {
        try {
            const { data } = await axios.get(`${API}/sessions/${sid}`);
            setSessionId(sid);
            setMessages(data.messages || []);
            setShowHistory(false);
            setError(''); setLive(''); setMeta(null);
        } catch { setError('讀不到這條對話'); }
    };

    const deleteSession = async (sid, e) => {
        e.stopPropagation();
        await axios.delete(`${API}/sessions/${sid}`).catch(() => {});
        if (sid === sessionId) { setSessionId(null); setMessages([]); }
        loadSessions();
    };

    const newChat = () => {
        closeStream();
        setSessionId(null); setMessages([]); setLive(''); setMeta(null);
        setError(''); setStreaming(false); setShowHistory(false);
        inputRef.current?.focus();
    };

    const closePanel = () => {
        setOpen(false); setShowHistory(false); setShowContext(false);
        window.requestAnimationFrame(() => triggerRef.current?.focus());
    };

    const toggleHistory = () => {
        setShowHistory(v => !v); setShowContext(false); loadSessions();
    };

    const toggleContext = () => {
        setShowContext(v => !v); setShowHistory(false);
    };

    const stopResponse = () => {
        closeStream();
        if (live) {
            setMessages(ms => [...ms, { id: `stopped-${Date.now()}`, role: 'assistant', content: live }]);
        }
        setLive(''); setStreaming(false); setMeta(null);
    };

    const toggleStar = async (mid, next) => {
        setMessages(ms => ms.map(m => (m.id === mid ? { ...m, starred: next } : m)));
        await axios.patch(`${API}/messages/${mid}`, { starred: next }).catch(() => {});
    };

    const ask = (question) => {
        const q = (question ?? input).trim();
        if (!q || streaming) return;

        setLastQuestion(q);
        setInput(''); setError(''); setLive(''); setMeta(null); setStreaming(true);
        setMessages(ms => [...ms, { id: `tmp-${Date.now()}`, role: 'user', content: q }]);

        const params = new URLSearchParams({ q });
        if (ticker) params.set('ticker', ticker);
        if (sessionId) params.set('session_id', String(sessionId));
        params.set('page', location);
        if (contextMode === 'custom' && selectedSections.length) {
            params.set('sections', selectedSections.join(','));
        }
        const es = new EventSource(`${API}/stream?${params}`);
        esRef.current = es;

        let buffer = '';
        let used = [];    // meta 事件的內容留在 closure：done 讀 state 會讀到舊值
        let references = [];
        es.addEventListener('meta', (e) => {
            const d = JSON.parse(e.data);
            used = d.used || [];
            references = d.references || [];
            setSessionId(d.session_id);
            setMeta(d);
        });
        es.addEventListener('delta', (e) => {
            buffer += JSON.parse(e.data).text;
            setLive(buffer);
        });
        es.addEventListener('done', (e) => {
            const d = JSON.parse(e.data);
            setMessages(ms => [...ms, {
                id: d.message_id, role: 'assistant', content: buffer,
                sections: used, references, duration_ms: d.duration_ms, starred: false,
            }]);
            setLive(''); setStreaming(false); closeStream(); loadSessions();
        });
        es.addEventListener('error', (e) => {
            let detail = '連線中斷';
            try { detail = JSON.parse(e.data).detail; } catch { /* 連線層錯誤沒有 data */ }
            setError(detail);
            if (buffer) setMessages(ms => [...ms, { id: `err-${Date.now()}`, role: 'assistant', content: buffer }]);
            setLive(''); setStreaming(false); closeStream();
        });
        es.onerror = () => {
            if (!esRef.current) return;      // done 之後的正常關閉
            setError(prev => prev || '連線中斷');
            setLive(''); setStreaming(false); closeStream();
        };
    };

    const onKeyDown = (e) => {
        if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); ask(); }
    };

    return (
        <>
            {/* 貼在右緣正中的圓鈕，只有圖示 —— 它跟著你捲頁，不占版面也不搶字。
                開跟收是同一顆：打開後它留在原地變成「－」，面板讓出它的位置。
                手機上面板是全螢幕，圓鈕會蓋住內容 → 打開時藏起來，改用標題列的 ✕。 */}
            <button
                ref={triggerRef}
                onClick={() => setOpen(true)}
                title={`問 ${scopeLabel}`}
                aria-label={`開啟 Radar AI，問 ${scopeLabel}`}
                aria-expanded={open}
                aria-controls="stock-chat-panel"
                className={`stock-chat-trigger ui-focus cursor-pointer fixed right-4 z-[402] h-12 items-center justify-center gap-2 rounded-[var(--radius-control)] bg-[var(--color-accent)] px-3.5 text-[var(--color-accent-ink)] transition-[background-color,opacity] duration-200 hover:bg-[var(--color-accent-hover)] ${
                    open ? 'hidden' : 'flex'}`}
            >
                <MessageSquare size={18} aria-hidden="true" />
                <span className="hidden text-xs font-semibold sm:inline">問 {scopeLabel}</span>
            </button>

            {/* 面板預設靠右垂直置中，貼在圓鈕左邊長出來；拖過之後改用記住的位置 */}
            {open && (
                <div ref={panelRef}
                    id="stock-chat-panel"
                    role="dialog"
                    aria-modal="false"
                    aria-labelledby="stock-chat-title"
                    style={floating ? { left: layout.x, top: layout.y, width: layout.w, height: layout.h, right: 'auto', bottom: 'auto', transform: 'none' } : undefined}
                    className="stock-chat-panel fixed z-[401] flex flex-col overflow-hidden glass
                                right-0 bottom-0 w-screen h-[100dvh] rounded-none border-0
                                sm:right-20 sm:bottom-auto sm:top-1/2 sm:-translate-y-1/2
                                sm:w-[460px] sm:h-[min(82vh,720px)] sm:rounded-[var(--radius-panel)]
                                sm:border sm:border-[var(--glass-border)]
                                shadow-[0_20px_60px_rgba(10,11,13,0.28)]">
                    {/* Header */}
                    <div onPointerDown={startGesture('move')} {...gestureHandlers} onDoubleClick={resetLayout}
                        title={isDesktop ? '拖曳移動・雙擊回到預設位置' : undefined}
                        className="flex min-h-14 items-center gap-2 border-b border-[var(--color-rule)] bg-[var(--color-surface)] px-3.5 py-2.5 sm:cursor-grab sm:active:cursor-grabbing touch-none select-none">
                        <GripVertical size={14} className="hidden sm:block -ml-2 -mr-1 text-[var(--text-muted)] shrink-0" />
                        {(showHistory || showContext) ? (
                            <IconBtn title="回到對話" onClick={() => { setShowHistory(false); setShowContext(false); }}>
                                <ChevronLeft size={16} />
                            </IconBtn>
                        ) : (
                            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[var(--radius-control)] bg-[var(--color-graphite)] text-[var(--color-accent)]">
                                <MessageSquare size={15} aria-hidden="true" />
                            </div>
                        )}
                        <div className="min-w-0 flex-1">
                            <h2 id="stock-chat-title" className="truncate text-sm font-semibold leading-tight">
                                {showHistory ? '歷史對話' : showContext ? '資料來源' : 'Radar AI'}
                            </h2>
                            <p className="mt-0.5 truncate text-[11px] text-[var(--color-muted)]">
                                {showHistory ? `查看 ${scopeLabel} 的過往問答` : showContext ? '控制 AI 可以讀取的資料' : (pageContext?.label || `目前範圍：${scopeLabel}`)}
                            </p>
                        </div>
                        <div className="flex-1" />
                        {!showHistory && !showContext && <IconBtn title="新對話" onClick={newChat}><Plus size={16} /></IconBtn>}
                        {!showHistory && !showContext && <IconBtn title="歷史對話" onClick={toggleHistory}><History size={16} /></IconBtn>}
                        <IconBtn title="關閉 Radar AI" onClick={closePanel}><X size={16} /></IconBtn>
                    </div>

                    {!showHistory && !showContext && (
                        <div className="flex items-center gap-2 border-b border-[var(--color-rule)] bg-[var(--color-paper-2)] px-3.5 py-2">
                            <span className={`h-2 w-2 rounded-full ${contextMode === 'auto' ? 'bg-[var(--color-positive)]' : 'bg-[var(--color-accent)]'}`} aria-hidden="true" />
                            <span className="min-w-0 flex-1 truncate text-[11px] text-[var(--color-ink-2)]">
                                {contextMode === 'auto' ? 'AI 自動選擇資料' : `固定 ${selectedSections.length} 個資料源`}
                            </span>
                            <button onClick={toggleContext}
                                className="ui-focus inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-[var(--radius-control)] px-2 text-[11px] font-semibold text-[var(--color-accent-hover)] hover:bg-[var(--color-accent-soft)]">
                                <SlidersHorizontal size={13} aria-hidden="true" />
                                管理資料源
                            </button>
                        </div>
                    )}

                    {showContext && (
                        <ContextPanel
                            standalone
                            sections={dataChips}
                            pageContext={pageContext}
                            ticker={ticker}
                            mode={contextMode}
                            selected={selectedSections}
                            onModeChange={setContextMode}
                            onSelectedChange={setSelectedSections}
                        />
                    )}

                    {/* 這檔的歷史對話 */}
                    {showHistory && (
                        <HistoryPanel
                            sessions={sessions}
                            sessionId={sessionId}
                            ticker={ticker}
                            onOpen={openSession}
                            onDelete={deleteSession}
                        />
                    )}

                    {!showHistory && !showContext && <>
                    {/* 對話 */}
                    <div className="stock-chat-messages flex-1 overflow-y-auto px-3.5 py-4 space-y-4" aria-label="對話內容">
                        {messages.length === 0 && !live && (
                            <EmptyState scopeLabel={scopeLabel} isStock={!!ticker}
                                groups={suggestions} chips={dataChips} pageContext={pageContext}
                                onOpenContext={() => setShowContext(true)} onPick={ask}
                                onDraft={(t) => { setInput(t); inputRef.current?.focus(); }}
                                disabled={streaming} />
                        )}
                        {messages.map(m => <Bubble key={m.id} msg={m} onStar={toggleStar} />)}
                        {live && <Bubble msg={{ role: 'assistant', content: live }} streaming />}
                        {streaming && !live && (
                            <div className="flex items-center gap-2 text-xs text-[var(--text-muted)]">
                                <div className="w-3.5 h-3.5 border-2 border-[#0052ff] border-t-transparent rounded-full animate-spin" />
                                {meta?.used?.length ? `讀取 ${meta.used.join('、')}…` : '整理資料中…'}
                            </div>
                        )}
                        {error && (
                            <div role="alert" className="flex items-start gap-2 rounded-[var(--radius-control)] border border-[var(--color-negative)] bg-[var(--color-negative-soft)] px-3 py-2.5 text-xs text-[var(--color-negative)]">
                                <AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden="true" />
                                <span className="min-w-0 flex-1">{error}</span>
                                {lastQuestion && (
                                    <button type="button" onClick={() => ask(lastQuestion)} disabled={streaming}
                                        className="ui-focus inline-flex min-h-8 cursor-pointer items-center gap-1 rounded-[var(--radius-control)] border border-current px-2 font-semibold">
                                        <RotateCcw size={11} aria-hidden="true" />重試
                                    </button>
                                )}
                            </div>
                        )}
                        <span className="sr-only" role="status" aria-live="polite">
                            {streaming ? (live ? 'Radar AI 正在回答' : 'Radar AI 正在整理資料') : error ? error : (messages.length ? '回答完成' : '')}
                        </span>
                        <div ref={bottomRef} />
                    </div>

                    {/* 這輪踩了哪些資料 —— 回答可不可信看這排 */}
                    {meta?.used?.length > 0 && !streaming && (
                        <div className="px-4 py-2 border-t border-[var(--glass-border)] bg-[var(--bg-primary)] flex items-center gap-1 flex-wrap text-[10px] text-[var(--text-meta)]">
                            <span className="font-semibold text-[var(--text-body)] mr-0.5">本輪 context</span>
                            {meta.context_routing && (
                                <span className="px-1.5 py-0.5 rounded bg-[rgba(22,163,106,0.09)] text-[#16875b] font-semibold">
                                    {meta.context_routing === 'ai' ? 'AI 選擇' : meta.context_routing === 'custom' ? '手動指定' : '規則備援'}
                                </span>
                            )}
                            {meta.tickers?.length > 1 && (
                                <span className="px-1.5 py-0.5 rounded bg-[rgba(0,82,255,0.1)] text-[var(--accent-cyan)] font-semibold">
                                    {meta.tickers.join(' · ')}
                                </span>
                            )}
                            {/* 在個股頁問大盤時明講「這題沒用這檔的資料」，不然會以為答案漏看了這檔 */}
                            {ticker && meta.intent && meta.intent !== 'stock' && (
                                <span className="px-1.5 py-0.5 rounded bg-[rgba(0,82,255,0.1)] text-[var(--accent-cyan)] font-semibold">
                                    {meta.intent === 'market' ? '改問大盤' : `大盤 × ${ticker}`}
                                </span>
                            )}
                            {meta.themes?.map(t => (
                                <span key={t} className="px-1.5 py-0.5 rounded bg-[rgba(0,82,255,0.1)] text-[var(--accent-cyan)] font-semibold">
                                    {t} 族群
                                </span>
                            ))}
                            <Database size={10} />
                            {meta.used.map(s => (
                                <span key={s} className="px-1.5 py-0.5 rounded bg-[var(--bg-tertiary)]">{s}</span>
                            ))}
                            {meta.missing?.map(s => (
                                <span key={s} title="資料源本輪沒有回傳內容"
                                    className="px-1.5 py-0.5 rounded bg-[rgba(248,113,113,0.08)] text-[var(--accent-danger)]">缺 {s}</span>
                            ))}
                        </div>
                    )}

                    {/* 輸入 */}
                    <form className="border-t border-[var(--color-rule)] bg-[var(--color-surface)] px-3 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]" onSubmit={(event) => { event.preventDefault(); ask(); }}>
                        <label htmlFor="stock-chat-input" className="sr-only">輸入投資問題</label>
                        <div className="flex items-end gap-2">
                            <textarea
                                id="stock-chat-input"
                                ref={inputRef}
                                value={input}
                                onChange={e => setInput(e.target.value)}
                                onKeyDown={onKeyDown}
                                rows={1}
                                maxLength={2000}
                                aria-describedby="stock-chat-input-hint"
                                placeholder={ticker ? `問 ${ticker}：技術面、財報、估值…` : '問大盤、總經、板塊，或直接點名幾檔比較…'}
                                className="min-h-11 max-h-28 flex-1 resize-none overflow-y-auto rounded-[var(--radius-control)] border border-[var(--color-rule)] bg-[var(--color-paper)] px-3 py-2.5 text-sm leading-5 text-[var(--color-ink)] placeholder:text-[var(--color-muted)]"
                            />
                            <button
                                type={streaming ? 'button' : 'submit'}
                                onClick={streaming ? stopResponse : undefined}
                                disabled={!streaming && !input.trim()}
                                aria-label={streaming ? '停止產生回答' : '送出問題'}
                                aria-busy={streaming}
                                className="ui-focus flex h-11 min-w-11 cursor-pointer items-center justify-center rounded-[var(--radius-control)] bg-[var(--color-accent)] px-3 text-sm font-semibold text-[var(--color-accent-ink)] transition-colors duration-200 hover:bg-[var(--color-accent-hover)] disabled:cursor-not-allowed disabled:opacity-40"
                            >
                                {streaming ? <X size={16} aria-hidden="true" /> : <Send size={16} aria-hidden="true" />}
                            </button>
                        </div>
                        <div id="stock-chat-input-hint" className="mt-1.5 flex items-center justify-between gap-2 px-0.5 text-[10px] text-[var(--color-muted)]">
                            <span>Enter 送出 · Shift + Enter 換行</span>
                            <span>{input.length}/2000</span>
                        </div>
                    </form>
                    </>}

                    {/* 右下角拉把：改大小（桌機才有） */}
                    <div onPointerDown={startGesture('resize')} {...gestureHandlers}
                        title="拖曳調整大小"
                        className="hidden sm:block absolute right-0 bottom-0 w-4 h-4 cursor-nwse-resize touch-none"
                        style={{ background: 'linear-gradient(135deg, transparent 50%, var(--text-muted) 50%, var(--text-muted) 58%, transparent 58%, transparent 70%, var(--text-muted) 70%, var(--text-muted) 78%, transparent 78%)', opacity: 0.6 }} />
                </div>
            )}
        </>
    );
}

function HistoryPanel({ sessions, sessionId, ticker, onOpen, onDelete }) {
    return (
        <section aria-label="歷史對話" className="flex min-h-0 flex-1 flex-col bg-[var(--color-paper)]">
            <div className="min-h-0 flex-1 overflow-y-auto p-3.5">
                {sessions.length === 0 ? (
                    <div className="flex h-full min-h-56 flex-col items-center justify-center px-6 text-center">
                        <div className="flex h-11 w-11 items-center justify-center rounded-[var(--radius-card)] bg-[var(--color-paper-2)] text-[var(--color-muted)]">
                            <History size={19} aria-hidden="true" />
                        </div>
                        <h3 className="mt-3 text-sm font-semibold">還沒有歷史對話</h3>
                        <p className="mt-1 max-w-[30ch] text-xs leading-relaxed text-[var(--color-muted)]">
                            問過{ticker ? ` ${ticker}` : '大盤'}的問題會自動保存在這裡。
                        </p>
                    </div>
                ) : (
                    <div className="space-y-2">
                        {sessions.map(s => (
                            <article key={s.id} className={`flex items-center gap-2 rounded-[var(--radius-card)] border p-2 transition-colors duration-200 ${s.id === sessionId ? 'border-[var(--color-accent)] bg-[var(--color-accent-soft)]' : 'border-[var(--color-rule)] bg-[var(--color-surface)] hover:border-[var(--color-rule-strong)]'}`}>
                                <button type="button" onClick={() => onOpen(s.id)} className="ui-focus min-w-0 flex-1 cursor-pointer rounded-[var(--radius-control)] px-1 py-1 text-left">
                                    <span className="block truncate text-sm font-medium text-[var(--color-ink)]">{s.title}</span>
                                    <span className="mt-1 block text-[10px] text-[var(--color-muted)]">
                                        {s.message_count ? `${Math.ceil(s.message_count / 2)} 問 · ` : ''}{(s.updated_at || '').slice(5, 16).replace('T', ' ')}
                                    </span>
                                </button>
                                <button type="button" onClick={(event) => onDelete(s.id, event)} aria-label={`刪除對話：${s.title}`}
                                    className="ui-focus flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-control)] text-[var(--color-muted)] hover:bg-[var(--color-negative-soft)] hover:text-[var(--color-negative)]">
                                    <Trash2 size={14} aria-hidden="true" />
                                </button>
                            </article>
                        ))}
                    </div>
                )}
            </div>
            <div className="border-t border-[var(--color-rule)] bg-[var(--color-surface)] p-3">
                <Link href="/qa" className="ui-focus flex min-h-11 cursor-pointer items-center justify-center gap-2 rounded-[var(--radius-control)] border border-[var(--color-rule)] text-xs font-semibold text-[var(--color-ink-2)] hover:border-[var(--color-rule-strong)] hover:bg-[var(--color-paper-2)]">
                    <ScrollText size={14} aria-hidden="true" />查看全部問答與標記
                </Link>
            </div>
        </section>
    );
}

function ContextPanel({ sections, pageContext, ticker, mode, selected, onModeChange, onSelectedChange, standalone = false }) {
    const eligible = sections.filter(s => s.scope !== 'theme');
    const groups = [
        ['stock', ticker ? `${ticker} 個股資料` : '個股資料'],
        ['market', '大盤與我的組合'],
        ['theme', '問句觸發的族群資料'],
    ];

    const useCustom = () => {
        if (!selected.length) {
            onSelectedChange(eligible.filter(s => s.default).map(s => s.key));
        }
        onModeChange('custom');
    };
    const toggle = (key) => {
        if (selected.includes(key)) {
            if (selected.length === 1) return;
            onSelectedChange(selected.filter(k => k !== key));
        } else {
            onSelectedChange([...selected, key]);
        }
    };

    return (
        <section aria-label="LLM context 控制台"
            className={`${standalone ? 'min-h-0 flex-1' : 'max-h-[48%] border-b'} overflow-y-auto border-[var(--color-rule)] bg-[var(--color-paper-2)]`}>
            <div className="sticky top-0 z-10 px-4 pt-3 pb-2 bg-[var(--bg-secondary)] border-b border-[var(--glass-border)]">
                <div className="flex items-start gap-2.5">
                    <div className="mt-0.5 w-7 h-7 rounded-lg bg-[rgba(0,82,255,0.1)] flex items-center justify-center shrink-0">
                        <Database size={13} className="text-[var(--accent-cyan-text)]" />
                    </div>
                    <div className="min-w-0 flex-1">
                        <h3 className="text-[13px] font-semibold text-[var(--text-primary)]">LLM 這次能讀什麼</h3>
                        <p className="text-[11px] leading-relaxed text-[var(--text-muted)]">
                            AI 可調用下列全部資料。{pageContext?.label || '目前頁面'}只是一條輔助線索，不會限制回答範圍。
                        </p>
                    </div>
                </div>
                <div className="grid grid-cols-2 gap-1 mt-3 p-1 rounded-lg bg-[var(--bg-primary)] border border-[var(--glass-border)]">
                    <button onClick={() => onModeChange('auto')}
                        className={`ui-focus cursor-pointer rounded-md px-2 py-1.5 text-[11px] font-semibold transition-colors ${mode === 'auto' ? 'bg-[var(--bg-tertiary)] text-[var(--text-primary)] shadow-sm' : 'text-[var(--text-muted)]'}`}>
                        AI 自主規劃 <span className="font-normal">· 建議</span>
                    </button>
                    <button onClick={useCustom}
                        className={`ui-focus cursor-pointer rounded-md px-2 py-1.5 text-[11px] font-semibold transition-colors ${mode === 'custom' ? 'bg-[var(--bg-tertiary)] text-[var(--text-primary)] shadow-sm' : 'text-[var(--text-muted)]'}`}>
                        自己指定{mode === 'custom' ? ` · ${selected.length}` : ''}
                    </button>
                </div>
            </div>

            <div className="px-4 py-3 space-y-4">
                {groups.map(([scope, title]) => {
                    const list = sections.filter(s => s.scope === scope);
                    if (!list.length || (scope === 'stock' && !ticker)) return null;
                    const automaticOnly = scope === 'theme';
                    return (
                        <div key={scope}>
                            <div className="flex items-center gap-2 mb-1.5">
                                <span className="text-[10px] font-semibold tracking-wide text-[var(--text-meta)]">{title}</span>
                                <span className="h-px flex-1 bg-[var(--glass-border)]" />
                                {automaticOnly && <span className="text-[9px] text-[var(--text-muted)]">辨識族群後自動加入</span>}
                            </div>
                            <div className="space-y-1">
                                {list.map(s => {
                                    const checked = mode === 'auto' ? true : selected.includes(s.key);
                                    return (
                                        <button key={s.key} disabled={mode === 'auto' || automaticOnly}
                                            onClick={() => toggle(s.key)}
                                            className={`ui-focus w-full text-left flex items-start gap-2.5 rounded-lg px-2.5 py-2 border transition-colors ${mode === 'custom' && !automaticOnly ? 'cursor-pointer hover:border-[rgba(0,82,255,0.35)]' : 'cursor-default'} ${checked ? 'bg-[rgba(0,82,255,0.055)] border-[rgba(0,82,255,0.18)]' : 'bg-transparent border-transparent'}`}>
                                            <span className={`mt-0.5 w-4 h-4 rounded flex items-center justify-center shrink-0 border ${checked ? 'bg-[#0052ff] border-[#0052ff] text-white' : 'border-[var(--glass-border)] text-transparent'}`}>
                                                <Check size={10} strokeWidth={3} />
                                            </span>
                                            <span className="min-w-0 flex-1">
                                                <span className="flex items-center gap-1.5">
                                                    <span className="text-[11.5px] font-semibold text-[var(--text-body)]">{s.label}</span>
                                                    {s.default && <span className="text-[9px] text-[var(--accent-cyan-text)]">常用</span>}
                                                </span>
                                                <span className="block mt-0.5 text-[10px] leading-relaxed text-[var(--text-muted)]">{s.description}</span>
                                                <span className="mt-1 flex items-center gap-2 text-[9px] text-[var(--text-meta)]">
                                                    <span>{s.source}</span>
                                                    <span className="flex items-center gap-0.5"><Clock3 size={8} />{s.freshness}</span>
                                                </span>
                                            </span>
                                        </button>
                                    );
                                })}
                            </div>
                        </div>
                    );
                })}
                <div className="flex items-start gap-1.5 rounded-lg bg-[var(--bg-primary)] px-2.5 py-2 text-[10px] leading-relaxed text-[var(--text-muted)]">
                    <Info size={11} className="mt-0.5 shrink-0" />
                    自動模式中，勾選代表 AI 有權調用，不代表每題都會全部抓取；回答下方會列出本輪實際使用與缺少的 context。
                </div>
            </div>
        </section>
    );
}

function IconBtn({ children, onClick, title, active }) {
    return (
        <button type="button" title={title} aria-label={title} onClick={onClick}
            className={`ui-focus flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-control)] border transition-colors duration-200 ${
                active
                    ? 'bg-[rgba(0,82,255,0.12)] border-[rgba(0,82,255,0.35)] text-[var(--accent-cyan)]'
                    : 'bg-[var(--bg-primary)] border-[var(--glass-border)] text-[var(--text-secondary)] hover:text-[var(--accent-cyan)]'}`}>
            {children}
        </button>
    );
}

function EmptyState({ scopeLabel, isStock, groups, chips, pageContext, onOpenContext, onPick, onDraft, disabled }) {
    // 建議問題按主題分頁，不是一次攤十一顆 —— 攤開來是一面看起來都一樣的藥丸牆，
    // 反而看不出「這裡能問哪幾類問題」。一次只露一類，主題本身就是答案。
    const [tab, setTab] = useState(0);
    useEffect(() => { setTab(0); }, [scopeLabel]);
    const active = groups[tab] || groups[0];

    return (
        <div className="space-y-5">
            <div className="py-1 text-center">
                <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-[var(--radius-card)] bg-[var(--color-graphite)] text-[var(--color-accent)]">
                    {isStock ? <Target size={19} aria-hidden="true" /> : <Globe2 size={19} aria-hidden="true" />}
                </div>
                <h3 className="mt-3 text-base font-semibold text-[var(--color-ink)]">
                    問我關於{pageContext?.label || (isStock ? scopeLabel : '市場')}的問題
                </h3>
                <p className="mx-auto mt-1 max-w-[38ch] text-xs leading-relaxed text-[var(--color-muted)]">
                    我會自動查找個股、大盤、財報、持倉與筆記；你也可以直接比較多個股票代號。
                </p>
                <button onClick={onOpenContext}
                    className="ui-focus mt-2 inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-[var(--radius-control)] px-2 text-[11px] font-semibold text-[var(--color-accent-hover)] hover:bg-[var(--color-accent-soft)]">
                    <SlidersHorizontal size={12} aria-hidden="true" />{chips.length} 個可用資料源
                </button>
            </div>

            {/* 建議問題：主題分頁 + 該主題的題目 */}
            {groups.length > 0 && (
                <div>
                    <div role="tablist" aria-label="建議問題主題"
                        className="flex items-center gap-1 flex-wrap mb-2">
                        {groups.map((g, i) => (
                            <button key={g.topic} role="tab" aria-selected={i === tab}
                                onClick={() => setTab(i)}
                                className={`ui-focus cursor-pointer px-2.5 py-1 rounded-full text-[12px] font-medium border transition-colors duration-200 ${
                                    i === tab
                                        ? 'bg-[rgba(0,82,255,0.1)] border-[rgba(0,82,255,0.35)] text-[var(--accent-cyan-text)]'
                                        : 'bg-transparent border-[var(--glass-border)] text-[var(--text-meta)] hover:text-[var(--accent-cyan-text)] hover:border-[rgba(0,82,255,0.35)]'}`}>
                                {g.topic}
                            </button>
                        ))}
                    </div>
                    <div className="flex flex-col gap-1.5">
                        {(active?.items || []).slice(0, 4).map(q => (
                            <button key={q} onClick={() => onPick(q)} disabled={disabled}
                                className="ui-focus tap group flex cursor-pointer items-center gap-2 whitespace-normal rounded-lg border border-[var(--glass-border)] bg-[var(--bg-tertiary)] px-2.5 py-2 text-left text-[12.5px] leading-snug text-[var(--text-body)] transition-colors duration-200 hover:border-[rgba(0,82,255,0.4)] hover:bg-[rgba(0,82,255,0.06)] disabled:cursor-default disabled:opacity-40">
                                <span className="flex-1">{q}</span>
                                <ArrowRight size={13}
                                    className="shrink-0 text-[var(--text-muted)] group-hover:text-[var(--accent-cyan-text)]" />
                            </button>
                        ))}
                    </div>
                </div>
            )}

            {/* 跨標的：這是最不容易被發現的能力，給它一行明講 + 一鍵套用範例 */}
            <button onClick={() => onDraft(isStock ? `${scopeLabel} 跟 AMD 現在誰的估值比較合理？`
                                                   : 'NVDA 跟 AMD 現在誰的估值比較合理？')}
                className="ui-focus tap flex w-full cursor-pointer items-start gap-2 whitespace-normal rounded-lg border border-dashed border-[var(--glass-border)] px-2.5 py-2 text-left transition-colors duration-200 hover:border-[rgba(0,82,255,0.4)]">
                <Layers size={13} className="mt-0.5 shrink-0 text-[var(--text-meta)]" />
                <span className="text-[11.5px] leading-relaxed text-[var(--text-meta)]">
                    句子裡直接打上代號就能<span className="font-semibold text-[var(--text-body)]">跨標的比較</span>
                    （最多四檔）—— 點這裡看範例
                </span>
            </button>
        </div>
    );
}


function Bubble({ msg, streaming, onStar }) {
    if (msg.role === 'user') {
        return (
            <article className="flex justify-end" aria-label="你的問題">
                <div className="max-w-[86%] rounded-[var(--radius-card)] rounded-br-[var(--radius-control)] border border-[var(--color-accent)] bg-[var(--color-accent-soft)] px-3 py-2.5 text-sm leading-relaxed text-[var(--color-ink)] whitespace-pre-wrap">
                    {msg.content}
                </div>
            </article>
        );
    }
    return (
        <article className="space-y-1.5" aria-label="Radar AI 回答" aria-busy={streaming || undefined}>
            <div className="flex items-center gap-2 px-0.5 text-[10px] font-semibold uppercase tracking-wide text-[var(--color-muted)]">
                <span className="flex h-5 w-5 items-center justify-center rounded-[var(--radius-control)] bg-[var(--color-graphite)] text-[var(--color-accent)]">
                    <MessageSquare size={10} aria-hidden="true" />
                </span>
                Radar AI
            </div>
            <div className="rounded-[var(--radius-card)] border border-[var(--color-rule)] bg-[var(--color-surface)] px-3.5 py-3">
                <Markdown compact>{msg.content}</Markdown>
                {streaming && <span className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse bg-[var(--color-accent)] align-middle" aria-hidden="true" />}
                {!streaming && msg.references?.length > 0 && (
                    <details className="mt-3 pt-2.5 border-t border-[var(--glass-border)] group">
                        <summary className="cursor-pointer list-none flex items-center gap-1.5 text-[11px] font-semibold text-[var(--accent-cyan-text)]">
                            <Database size={11} />
                            查看 Reference 資料（{msg.references.length}）
                            <span className="ml-auto text-[9px] font-normal text-[var(--text-muted)] group-open:hidden">展開</span>
                        </summary>
                        <div className="mt-2 space-y-2">
                            {msg.references.map(ref => (
                                <div key={ref.id} className="rounded-lg bg-[var(--bg-primary)] border border-[var(--glass-border)] px-2.5 py-2">
                                    <div className="flex items-start gap-2 text-[10px]">
                                        <span className="font-bold text-[var(--accent-cyan-text)]">[{ref.id}]</span>
                                        <span className="font-semibold text-[var(--text-body)]">{ref.label}</span>
                                        {ref.as_of && <span className="ml-auto shrink-0 tabular-nums text-[var(--text-muted)]">{ref.as_of.replace('T', ' ')}</span>}
                                    </div>
                                    <div className="mt-1 text-[9px] text-[var(--text-meta)]">{ref.source}{ref.freshness ? ` · ${ref.freshness}` : ''}</div>
                                    <pre className="mt-1.5 whitespace-pre-wrap font-sans text-[10px] leading-relaxed text-[var(--text-secondary)] max-h-44 overflow-y-auto">{ref.excerpt}</pre>
                                </div>
                            ))}
                        </div>
                    </details>
                )}
            </div>
            {!streaming && msg.id && (
                <div className="flex items-center gap-2.5 pl-1 text-[10px] text-[var(--text-meta)]">
                    <button onClick={() => onStar?.(msg.id, !msg.starred)}
                        className={`ui-focus cursor-pointer flex items-center gap-1 hover:text-[var(--accent-amber-text)] ${msg.starred ? 'text-[var(--accent-amber-text)]' : ''}`}>
                        <Star size={10} fill={msg.starred ? 'currentColor' : 'none'} />
                        {msg.starred ? '已標記' : '標記'}
                    </button>
                    {msg.duration_ms != null && <span>{(msg.duration_ms / 1000).toFixed(1)}s</span>}
                    {msg.sections?.length > 0 && <span className="truncate">依據：{msg.sections.join('、')}</span>}
                </div>
            )}
        </article>
    );
}
