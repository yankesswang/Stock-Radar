// 螢光筆的定位：一篇筆記攤平成一條字串，標記記「原文＋前後文＋起點」，重開頁面時再找回來。
const CONTEXT = 32;
export const MAX_LENGTH = 5000;

/** 攤平 root 底下的文字；按鈕與圖表裡的字會變動，不算內文 */
export function flatten(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
        acceptNode: n => (n.parentElement.closest('button, svg, style, script, [data-live]') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    const nodes = [];
    let text = '';
    while (walker.nextNode()) {
        nodes.push({ node: walker.currentNode, start: text.length });
        text += walker.currentNode.data;
    }
    return { nodes, text };
}

/** 全文中 from–to 這段要存成什麼；頭尾空白不算。空的或太長回 null */
export function describe(text, from, to) {
    while (from < to && /\s/.test(text[from])) from++;
    while (to > from && /\s/.test(text[to - 1])) to--;
    if (from >= to || to - from > MAX_LENGTH) return null;
    return { text: text.slice(from, to), prefix: text.slice(Math.max(0, from - CONTEXT), from), suffix: text.slice(to, to + CONTEXT), start: from };
}

const same = (a, b) => { let n = 0; while (n < a.length && n < b.length && a[n] === b[n]) n++; return n; };
const reversed = (s) => [...s].reverse().join('');

/** 標記現在在全文的哪裡：同一句出現多次時比前後文，再比離原位置多遠。找不到回 -1 */
export function locate(text, mark) {
    let best = -1;
    let bestScore = -1;
    for (let at = text.indexOf(mark.text); at >= 0; at = text.indexOf(mark.text, at + 1)) {
        const end = at + mark.text.length;
        const score = same(reversed(text.slice(Math.max(0, at - mark.prefix.length), at)), reversed(mark.prefix))
            + same(text.slice(end, end + mark.suffix.length), mark.suffix);
        if (score > bestScore || (score === bestScore && Math.abs(at - mark.start) < Math.abs(best - mark.start))) {
            best = at;
            bestScore = score;
        }
    }
    return best;
}

/** 使用者選取的範圍 → 全文的 [from, to]；沒選到內文回 null */
export function offsetsOf(range, { nodes }) {
    const hit = nodes.filter(({ node }) => range.intersectsNode(node));
    if (!hit.length) return null;
    const first = hit[0];
    const last = hit[hit.length - 1];
    return [
        first.start + (first.node === range.startContainer ? range.startOffset : 0),
        last.start + (last.node === range.endContainer ? range.endOffset : last.node.length),
    ];
}

export function rangeAt({ nodes }, from, to) {
    const range = document.createRange();
    const head = nodes.findLast(n => n.start <= from);
    const tail = nodes.findLast(n => n.start < to);
    range.setStart(head.node, from - head.start);
    range.setEnd(tail.node, to - tail.start);
    return range;
}
