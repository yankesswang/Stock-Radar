import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Redo2, Trash2, Undo2 } from 'lucide-react';
import api from '../../lib/apiClient';
import { describe, flatten, locate, offsetsOf, rangeAt } from './highlights';

// 選一段字 → 跳出顏色 → 標起來；點已標的字可以換色或移除。
// Ctrl+Z／Ctrl+Shift+Z（或 Ctrl+Y）在這次開頁後的標記、換色、移除之間來回。
// 用 CSS Custom Highlight API 上色，不改 DOM，React 重繪不會打架。
const API = '/api/note-highlights';
const COLORS = [['yellow', '黃色'], ['green', '綠色'], ['pink', '粉紅色']];
const supported = typeof CSS !== 'undefined' && 'highlights' in CSS;

function useHighlights(noteKey) {
    const client = useQueryClient();
    const queryKey = ['note-highlights', noteKey];
    const { data } = useQuery({
        queryKey,
        queryFn: async ({ signal }) => (await api.get(API, { params: { key: noteKey }, signal })).data.items,
        enabled: supported && Boolean(noteKey),
        staleTime: 30_000,
        retry: 1,
    });
    const change = useMutation({
        mutationFn: async ({ id, color, mark }) => {
            if (mark) return (await api.post(API, { ...mark, key: noteKey, color })).data;
            if (color) return (await api.patch(`${API}/${id}`, { color })).data;
            await api.delete(`${API}/${id}`);
            return null;
        },
        onError: () => client.invalidateQueries({ queryKey }),
        onSuccess: (saved, { id }) => client.setQueryData(queryKey, (old = []) => {
            const rest = old.filter(m => m.id !== (saved?.id ?? id));
            return saved ? [...rest, saved] : rest;
        }),
    });
    return { marks: data, change };
}

export default function Highlighter({ noteKey, article }) {
    const { marks, change } = useHighlights(noteKey);
    const { mutate, reset } = change;
    const placed = useRef([]);              // [{ mark, range }]，點擊時用來找點到哪一個
    const menu = useRef(null);
    const [target, setTarget] = useState(null);     // { mark?, id?, color?, rect }
    const [history, setHistory] = useState({ past: [], future: [] });    // 每筆是要送出的動作，格式同 mutate 的參數
    const [notice, setNotice] = useState(null);     // { text }，過幾秒自己收掉

    // 內容會晚到（股價、逐字稿），DOM 一變就重新定位
    useEffect(() => {
        const root = article.current;
        if (!root || !marks) return undefined;
        let frame = 0;
        const paint = () => {
            frame = 0;
            const flat = flatten(root);
            placed.current = marks.flatMap(mark => {
                const at = locate(flat.text, mark);
                return at < 0 ? [] : [{ mark, range: rangeAt(flat, at, at + mark.text.length) }];
            });
            COLORS.forEach(([color]) => CSS.highlights.set(`note-${color}`,
                new Highlight(...placed.current.filter(p => p.mark.color === color).map(p => p.range))));
        };
        paint();
        const observer = new MutationObserver(() => { frame ||= requestAnimationFrame(paint); });
        observer.observe(root, { childList: true, subtree: true, characterData: true });
        return () => {
            observer.disconnect();
            cancelAnimationFrame(frame);
            COLORS.forEach(([color]) => CSS.highlights.delete(`note-${color}`));
        };
    }, [marks, article]);

    const show = useCallback((next) => { reset(); setTarget(next); }, [reset]);

    useEffect(() => {
        const root = article.current;
        if (!root || !marks) return undefined;
        let timer = 0;
        let pressed = false;
        const read = () => {
            const selection = window.getSelection();
            if (!selection.rangeCount || selection.isCollapsed) return;
            const range = selection.getRangeAt(0);
            if (!range.intersectsNode(root)) return;
            const flat = flatten(root);
            const span = offsetsOf(range, flat);
            const mark = span && describe(flat.text, ...span);
            if (!mark) return;
            const rects = range.getClientRects();
            const old = placed.current.find(p => p.mark.text === mark.text && locate(flat.text, p.mark) === mark.start)?.mark;
            show({ mark, id: old?.id, color: old?.color, rect: rects[rects.length - 1] || range.getBoundingClientRect() });
        };
        // 拖曳中不跳；放開、或手機拉選取把手停下來才跳
        const later = () => { clearTimeout(timer); if (!pressed) timer = setTimeout(read, 200); };
        const down = (e) => {
            if (menu.current?.contains(e.target)) return;
            pressed = true;
            setTarget(null);
        };
        const up = () => { pressed = false; later(); };
        const click = (e) => {
            if (!window.getSelection().isCollapsed || e.target.closest('a, button, summary')) return;
            for (const { mark, range } of placed.current.toReversed()) {
                const rect = [...range.getClientRects()].find(r => e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom);
                if (rect) { show({ id: mark.id, color: mark.color, rect }); return; }
            }
        };
        const close = () => setTarget(null);
        const escape = (e) => { if (e.key === 'Escape') close(); };
        document.addEventListener('selectionchange', later);
        document.addEventListener('pointerdown', down);
        document.addEventListener('pointerup', up);
        document.addEventListener('pointercancel', up);
        document.addEventListener('keydown', escape);
        window.addEventListener('scroll', close, { passive: true });
        root.addEventListener('click', click);
        return () => {
            clearTimeout(timer);
            document.removeEventListener('selectionchange', later);
            document.removeEventListener('pointerdown', down);
            document.removeEventListener('pointerup', up);
            document.removeEventListener('pointercancel', up);
            document.removeEventListener('keydown', escape);
            window.removeEventListener('scroll', close);
            root.removeEventListener('click', click);
        };
    }, [marks, article, show]);

    // 每個動作做完都留下反向動作：新動作與下一步放進 past，上一步放進 future
    const run = (step, kind, text) => {
        if (!step || change.isPending) return;
        const old = marks?.find(m => m.id === step.id);
        const drop = (h) => (kind === 'undo' ? { ...h, past: h.past.slice(0, -1) } : kind === 'redo' ? { ...h, future: h.future.slice(0, -1) } : h);
        const gone = () => { setHistory(drop); setNotice({ text: '這個標記已經不在了' }); };
        setTarget(t => (kind === 'new' ? t : null));
        if (!old && !step.mark) { gone(); return; }
        mutate(step, {
            onSuccess: (saved) => {
                const back = !saved ? { id: old.id, mark: old, color: old.color } : step.mark ? { id: saved.id } : { id: old.id, color: old.color };
                // 移除後加回來的標記會換 id，其他步驟要跟著指到新的
                const follow = (list) => (step.mark && step.id ? list.map(s => (s.id === step.id ? { ...s, id: saved.id } : s)) : list);
                setHistory((h) => {
                    const { past, future } = drop(h);
                    return kind === 'undo' ? { past: follow(past), future: [...follow(future), back] }
                        : { past: [...follow(past), back], future: kind === 'new' ? [] : follow(future) };
                });
                setNotice({ text });
                window.getSelection().removeAllRanges();
                setTarget(null);
            },
            onError: (error) => {
                if (error.response?.status === 404) gone();       // 已在別的裝置移除
                else if (kind !== 'new') setNotice({ text: '沒有存成功，請再試一次' });
            },
        });
    };
    const undo = () => run(history.past.at(-1), 'undo', '已復原');
    const redo = () => run(history.future.at(-1), 'redo', '已重做');

    useEffect(() => {
        const onKey = (e) => {
            const key = e.key.toLowerCase();
            if (!(e.ctrlKey || e.metaKey) || e.altKey || !(key === 'z' || (key === 'y' && !e.shiftKey))) return;
            const forward = key === 'y' || e.shiftKey;
            if (!(forward ? history.future : history.past).length) return;
            if (e.target.closest?.('input, textarea, select, [contenteditable]')) return;   // 打字時留給輸入框自己復原
            e.preventDefault();
            if (forward) redo(); else undo();
        };
        document.addEventListener('keydown', onKey);
        return () => document.removeEventListener('keydown', onKey);
    });

    useEffect(() => {
        if (!notice) return undefined;
        const timer = setTimeout(() => setNotice(null), 6000);
        return () => clearTimeout(timer);
    }, [notice]);

    // 放在選取的下方（手機的系統選單在上方），貼到邊就往內收
    useLayoutEffect(() => {
        const box = menu.current;
        if (!box || !target) return;
        const { rect } = target;
        const below = rect.bottom + 8;
        box.style.left = `${Math.max(8, Math.min(rect.right - box.offsetWidth / 2, document.documentElement.clientWidth - box.offsetWidth - 8))}px`;
        box.style.top = `${below + box.offsetHeight > window.innerHeight ? Math.max(8, rect.top - box.offsetHeight - 8) : below}px`;
    }, [target]);

    const old = target?.id && marks?.find(m => m.id === target.id);
    return (
        <>
            {target && (
                <div ref={menu} role="toolbar" aria-label="螢光筆" className="note-highlighter" onPointerDown={e => e.preventDefault()}>
                    {COLORS.map(([color, name]) => (
                        <button key={color} type="button" title={name} aria-label={`${name}螢光筆`} aria-pressed={target.color === color} disabled={change.isPending}
                            onClick={() => {
                                if (!old) run({ mark: target.mark, color }, 'new', '已標記');
                                else if (old.color === color) setTarget(null);
                                else run({ id: old.id, color }, 'new', '已換顏色');
                            }}>
                            <span style={{ background: `var(--mark-${color})` }} />
                        </button>
                    ))}
                    {old && (
                        <button type="button" title="移除標記" aria-label="移除標記" disabled={change.isPending}
                            onClick={() => run({ id: old.id }, 'new', '已移除標記')}>
                            <Trash2 size={16} aria-hidden="true" />
                        </button>
                    )}
                    {history.past.length > 0 && (
                        <button type="button" title="上一步（Ctrl+Z）" aria-label="上一步" disabled={change.isPending} onClick={undo}>
                            <Undo2 size={16} aria-hidden="true" />
                        </button>
                    )}
                    {history.future.length > 0 && (
                        <button type="button" title="下一步（Ctrl+Shift+Z）" aria-label="下一步" disabled={change.isPending} onClick={redo}>
                            <Redo2 size={16} aria-hidden="true" />
                        </button>
                    )}
                    {change.isError && <span role="alert">沒有存成功</span>}
                </div>
            )}
            {notice && (
                <div role="status" className="note-highlighter note-undo">
                    <span>{notice.text}</span>
                    {history.past.length > 0 && <button type="button" title="Ctrl+Z" disabled={change.isPending} onClick={undo}><Undo2 size={15} aria-hidden="true" />上一步</button>}
                    {history.future.length > 0 && <button type="button" title="Ctrl+Shift+Z" disabled={change.isPending} onClick={redo}><Redo2 size={15} aria-hidden="true" />下一步</button>}
                </div>
            )}
        </>
    );
}
