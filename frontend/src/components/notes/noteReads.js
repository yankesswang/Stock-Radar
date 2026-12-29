import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/apiClient';

// 已讀標記存在後端（note_reads）。筆記庫首頁、各分頁、閱讀頁要算出同一個 key。
const API = '/api/note-reads';
const KEY = ['note-reads'];

export const financeReadKey = (item) => `finance:${(item.url || '').split(/[?#]/)[0].replace(/\/+$/, '').toLowerCase() || item.title}`;
export const videoReadKey = (id) => `video:${id}`;
export const podcastReadKey = (id) => `podcast:${id}`;

export function useNoteReads() {
    const client = useQueryClient();
    const { data } = useQuery({
        queryKey: KEY,
        queryFn: async ({ signal }) => new Set((await api.get(API, { signal })).data.keys),
        staleTime: 30_000,
        retry: 1,
    });
    const change = useMutation({
        mutationFn: (mark) => api.put(API, mark),
        // 先改畫面，失敗再改回來
        onMutate: async ({ key, read }) => {
            await client.cancelQueries({ queryKey: KEY });
            client.setQueryData(KEY, (old) => {
                const next = new Set(old);
                if (read) next.add(key); else next.delete(key);
                return next;
            });
        },
        onError: (_, { key, read }) => client.setQueryData(KEY, (old) => {
            const next = new Set(old);
            if (read) next.delete(key); else next.add(key);
            return next;
        }),
        onSettled: () => client.invalidateQueries({ queryKey: KEY }),
    });
    return {
        ready: Boolean(data),       // 讀不到已讀紀錄時不顯示標記，免得全部看起來像未讀
        reads: data,
        failed: change.isError,
        toggle: (key) => change.mutate({ key, read: !data?.has(key) }),
    };
}
