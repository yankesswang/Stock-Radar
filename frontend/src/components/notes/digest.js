// 電子報筆記是一整份 markdown；閱讀頁要一段一張卡，這裡把它拆開。

// 內文開頭的「📖 來源」移到標題列；早期筆記還夾著一段 frontmatter，都不該當正文顯示
function splitSource(content) {
    const m = /^\s*>\s*📖\s*來源：([^（\n]+)（(\d{4}-\d{2}-\d{2})）[^\n]*\n/.exec(content);
    const body = (m ? content.slice(m[0].length) : content).replace(/^\s*---\n(?:[^\n]*\n)*?(?:---\n|(?=\n*## ))/, '')
        .replace(/\$(\d[\d.,]*(?:[-~]\d[\d.,]*)?\s?[BMKT]?)\$(?!\d)/g, '$$$1');      // 「$38.7B$」多一個錢號
    // 整理時引言框被包了兩層：「> 💡 **> **投資含義**：…**」
    const quoted = body.replace(/^(>\s*\S+\s+)\*\*>\s*(.*?)\*\*[ \t]*$/gm, '$1$2');
    return { source: m?.[1].trim(), date: m?.[2], body: quoted };
}

// 「一、」「二、 」換成卡片上的 01、02
const plainTitle = (title) => title.replace(/^[一二三四五六七八九十]+、\s*/, '').trim();

// TL;DR 是「- **欄位**：內容」，欄位底下可能還有縮排的子項
function splitTldr(text) {
    const parts = [];
    text.split('\n').forEach(line => {
        const m = /^[-*]\s+\*\*(.+?)\*\*\s*[：:]?\s*(.*)$/.exec(line);
        if (m) parts.push([m[1].replace(/[：:]$/, '').trim(), [m[2]]]);
        else if (parts.length) parts[parts.length - 1][1].push(line.replace(/^ {2,4}/, ''));
        else if (line.trim()) parts.push(['', [line]]);
    });
    const done = parts.map(([label, lines]) => [label, lines.join('\n').trim()]).filter(([, body]) => body);
    const main = done.findIndex(([label]) => label === '核心主張' || label === '');
    return { lead: main >= 0 ? done[main][1] : '', extras: done.filter((_, i) => i !== main).map(([label, body]) => [label || '補充', body]) };
}

// 同一組「粗體標籤＋說明」偶爾被模型縮排。只有標籤、沒有說明的父項仍保留分組。
function alignLabels(lines) {
    const labeled = /^- \*\*[^*]+\*\*[：:]\s*\S/;
    let peer = false;
    let fence = false;
    return lines.map(line => {
        if (/^\s*```/.test(line)) fence = !fence;
        if (fence) return line;
        if (peer && /^ {2,4}- /.test(line) && labeled.test(line.trimStart())) return line.trimStart();
        if (line.trim()) peer = labeled.test(line);
        return line;
    });
}

export function parseDigest(content) {
    const { source, date, body } = splitSource(content);
    const [intro, ...rest] = `\n${body}`.split(/\n## +/);
    const all = rest.map(part => {
        const [title, ...lines] = part.split('\n');
        const prose = /^TL;?DR/i.test(title) ? lines : alignLabels(lines);
        const text = prose.join('\n').replace(/\n-{3,}\s*$/, '').trim();
        return { title: plainTitle(title), body: text, outline: [...text.matchAll(/^### +(?:\d+-\d+\s+)?(.+)$/gm)].map(m => m[1].trim()) };
    });
    const at = all.findIndex(c => /^TL;?DR/i.test(c.title));
    const chapters = all.filter((_, i) => i !== at);
    if (intro.trim()) chapters.unshift({ title: '前言', body: intro.trim(), outline: [] });
    const tldr = at >= 0 ? splitTldr(all[at].body) : { lead: '', extras: [] };
    // Some older newsletters put all trading instructions under the collapsed TL;DR.
    const advice = tldr.extras.find(([label]) => label === '操作建議');
    if (chapters.length && advice && !chapters.some(c => /操作速覽/.test(c.title))
        && !/^(?:無|沒有|未提供|作者這篇沒有給操作建議)[。.]?$/.test(advice[1])) {
        chapters.unshift({ title: '操作速覽', body: advice[1], outline: [] });
        tldr.extras = tldr.extras.filter(entry => entry !== advice);
    }
    return { source, date, tldr, chapters };
}

const hostOf = (url) => { try { return new URL(url).hostname.replace(/^www\./, '').replace(/\.(substack\.com|com)$/, ''); } catch { return '電子報'; } };
export const sourceOf = (item) => item.source || hostOf(item.url);
export const slugOf = (item) => (item.url || '').split(/[?#]/)[0].split('/').filter(Boolean).pop() || item.title;

// Older digests sometimes put the trade setup under a longer heading.
export function priceChapter(chapters) {
    const overview = chapters.findIndex(c => /操作速覽/.test(c.title));
    return overview >= 0 ? overview : chapters.findIndex(c => /操作建議|操作策略|交易計畫|投資框架/.test(c.title));
}
