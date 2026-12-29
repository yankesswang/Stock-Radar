import { useState } from 'react';

/** 筆記封面：文章自己的圖 → 刊物的封面 → 圖示＋來源名稱。前一張讀不到就換下一張。 */
export default function NoteCover({ src, fallback, name, icon: Icon }) {
    const [failed, setFailed] = useState([]);
    const url = [src, fallback].find(u => u && !failed.includes(u));
    if (!url) return <span className="flex flex-col items-center gap-2 text-sm font-semibold">{Icon && <Icon size={22} />}{name}</span>;
    return <img src={url} alt="" loading="lazy" referrerPolicy="no-referrer" className={url === src ? undefined : 'is-source'}
        onError={() => setFailed(f => [...f, url])} />;
}

/** YouTube 封面：用 720p 縮圖。少數影片沒有，YouTube 會回一張 120px 的灰色替代圖（不會觸發 onError），這時退回 320px 的。 */
export function VideoCover({ id }) {
    const [missing, setMissing] = useState(null);
    const small = missing === id;
    return <img src={`https://i.ytimg.com/vi/${id}/${small ? 'mqdefault' : 'hq720'}.jpg`} alt="" loading="lazy" className="aspect-video h-full w-full object-cover"
        onLoad={e => { if (!small && e.currentTarget.naturalWidth <= 120) setMissing(id); }}
        onError={() => setMissing(id)} />;
}
