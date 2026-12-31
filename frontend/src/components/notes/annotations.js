import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';

const parser = unified().use(remarkParse).use(remarkGfm);
const normalize = s => s.replace(/^(>\s*\S+\s+)\*\*>\s*(.*?)\*\*[ \t]*$/, '$1$2').replace(/[\s*]/g, '');

// Cut only after complete Markdown blocks. A table row or a nested bullet
// belongs to its enclosing table or top-level list item.
export function annotate(chapters, check) {
    const cuts = chapters.map(() => new Map());
    const blocks = check?.tickers?.length ? chapters.flatMap(({ body }, chapter) =>
        parser.parse(body).children.flatMap(node => node.type === 'list' && !node.ordered ? node.children : [node])
            .filter(node => !['code', 'heading', 'definition'].includes(node.type))
            .map(({ position: { start, end } }) => ({
                chapter, end: end.offset, lines: body.slice(start.offset, end.offset).split('\n').map(normalize),
            }))) : [];

    function place(data, row, kind) {
        const key = normalize(kind === 'findings' ? row.anchor || '' : row.quote || '');
        if (!key || (kind === 'claims' && key.length < 6)) return false;
        const matches = blocks.filter(b => b.lines.some(line => kind === 'findings' ? line === key : line.includes(key)));
        if (matches.length !== 1) return false;
        const { chapter, end } = matches[0];
        const map = cuts[chapter];
        if (!map.has(end)) map.set(end, new Map());
        const group = map.get(end);
        if (!group.has(data.ticker)) group.set(data.ticker, { ticker: data.ticker, facts: data.facts, findings: [], claims: [] });
        group.get(data.ticker)[kind].push(row);
        return true;
    }

    const tickers = check?.tickers?.map(data => {
        // Keep the full numerical audit in the appendix for cross-checking.
        for (const c of data.claims || []) if (c.verdict !== 'unverified') place(data, c, 'claims');
        return { ...data, findings: (data.findings || []).filter(f => !place(data, f, 'findings')) };
    });
    const parts = chapters.map(({ body }, i) => {
        const result = [];
        let start = 0;
        for (const end of [...cuts[i].keys()].sort((a, b) => a - b)) {
            result.push({ text: body.slice(start, end), notes: [...cuts[i].get(end).values()] });
            start = end;
        }
        if (body.slice(start).trim()) result.push({ text: body.slice(start), notes: [] });
        return result;
    });
    return { parts, appendix: check && { ...check, tickers } };
}
