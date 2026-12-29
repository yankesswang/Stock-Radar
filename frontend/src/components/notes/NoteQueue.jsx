import { useEffect, useState } from 'react';
import { Link } from 'wouter';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ListChecks, RefreshCw, RotateCcw, X } from 'lucide-react';
import api from '../../lib/apiClient';
import './noteQueue.css';

const labels = { running: '處理中', queued: '排隊中', retrying: '等待重試', failed: '失敗', done: '已完成' };
const order = Object.keys(labels);
const verbs = { retry: '重試', cancel: '取消' };
const format = value => new Date(value).toLocaleString('zh-TW', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
});
const key = ['note-queue'];
const sources = ['YouTube', 'Podcast', 'Finance', 'Mimi', 'GCC'];
// 點進筆記再按上一頁，佇列要停在原本的分頁
const VIEW_KEY = 'stockradar.noteQueue';
const savedView = () => { try { return JSON.parse(sessionStorage.getItem(VIEW_KEY)) || {}; } catch { return {}; } };

function TaskTitle({ row }) {
    return row.href ? <Link href={row.href}>{row.title}</Link> : row.title;
}

export default function NoteQueue() {
    const [open, setOpen] = useState(() => new URLSearchParams(window.location.search).get('queue') === '1' || savedView().open === true);
    const [source, setSource] = useState(() => sources.find(s => s === savedView().source) || '');
    const [tab, setTab] = useState(() => savedView().tab || 'active');
    const [notice, setNotice] = useState('');
    useEffect(() => {
        try { sessionStorage.setItem(VIEW_KEY, JSON.stringify({ open, source, tab })); } catch { /* 存不了就算了 */ }
    }, [open, source, tab]);
    const client = useQueryClient();
    const query = useQuery({
        queryKey: key, queryFn: async ({ signal }) => (await api.get('/api/note-queue', { signal })).data,
        refetchInterval: open ? 10000 : 30000, retry: 1,
    });
    const change = useMutation({
        mutationFn: ({ row, action }) => api.post('/api/note-queue/' + row.id + '/' + action),
        onSuccess: (_, { action }) => setNotice(verbs[action] + '指令已送出'),
        onError: err => setNotice(err.response?.data?.error?.message || '無法確認操作結果，請重新整理'),
        onSettled: () => client.invalidateQueries({ queryKey: key }),
    });
    const data = query.data;
    const rows = data?.items ?? [];
    const subset = rows.filter(r => !source || r.source === source);
    const pending = r => r.status !== 'done';
    const count = rows.filter(pending).length;
    const visible = subset.filter(r => tab === 'active' ? pending(r) : tab === r.status)
        .sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status) ||
            (tab === 'done' ? -1 : 1) * (a.created || '').localeCompare(b.created || ''));
    const warnings = [...(data?.warnings ?? [])];
    if (query.isError) warnings.push('無法更新佇列，資料可能已過期');
    if (data?.online === false) warnings.push('Digital KOL 背景服務未回報，任務可能暫停');
    return (
        <section className="note-queue" aria-label="筆記佇列">
            <div className="nq-top">
                <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
                    <ListChecks size={18} />筆記佇列
                    <strong>{data ? (count ? count + ' 筆待處理' : warnings.length ? '狀態不完整' : '已清空') : query.isError ? '無法連線' : '讀取中…'}</strong>
                    {data && !query.isError && <span className="nq-summary">{order.slice(0, 4).map(s =>
                        <span key={s} data-state={s}>{labels[s]} {rows.filter(r => r.status === s).length}</span>)}</span>}
                    <ChevronDown size={16} style={{ transform: open ? 'rotate(180deg)' : undefined }} />
                </button>
                <button type="button" disabled={query.isFetching} aria-label="重新整理佇列" onClick={() => query.refetch()}>
                    <RefreshCw size={15} className={query.isFetching ? 'animate-spin' : ''} />
                </button>
            </div>
            {warnings.length > 0 && <p role="alert">{warnings.join(' · ')}</p>}
            {open && data && <>
                <div className="nq-toolbar">
                    <div role="group" aria-label="任務狀態">
                        {Object.entries({ active: '待處理', ...labels }).map(([s, label]) =>
                            <button type="button" key={s} aria-pressed={tab === s} onClick={() => setTab(s)}>
                                {label} {subset.filter(r => s === 'active' ? pending(r) : r.status === s).length}
                            </button>)}
                    </div>
                    <select aria-label="篩選佇列來源" value={source} onChange={e => setSource(e.target.value)}>
                        <option value="">全部來源</option>
                        {sources.map(s => <option key={s}>{s}</option>)}
                    </select>
                </div>
                {notice && <p role="status">{notice}</p>}
                <ul key={tab + source}>
                    {visible.map(row => <li key={row.id}>
                        <span className="nq-badge" data-state={row.status}>{labels[row.status]}</span>
                        <div className="nq-task">
                            <small>{[row.source, row.channel, row.stage, row.created && format(row.created)].filter(Boolean).join(' · ')}</small>
                            <h3><TaskTitle row={row} /></h3>
                            {row.message && <div>{row.message}</div>}
                            {row.retryAt && <div>預計 {format(row.retryAt)} 重試</div>}
                        </div>
                        {row.actions.map(action => <button type="button" key={action} disabled={change.isPending || query.isError}
                            onClick={() => {
                                if (action === 'cancel' && !window.confirm('確定取消「' + row.title + '」目前的任務？')) return;
                                setNotice('');
                                change.mutate({ row, action });
                            }}>
                            {action === 'retry' ? <RotateCcw size={13} /> : <X size={13} />}{verbs[action]}
                        </button>)}
                    </li>)}
                    {!visible.length && <li className="nq-empty">{warnings.length ? '目前沒有可顯示的資料，部分狀態無法確認' :
                        tab === 'active' && !source ? '佇列已清空，目前沒有待處理的筆記。' : '沒有符合條件的任務'}</li>}
                </ul>
                <footer>更新於 {format(query.dataUpdatedAt)} · 每 10 秒更新 · 已完成顯示近 7 天紀錄</footer>
            </>}
        </section>
    );
}
