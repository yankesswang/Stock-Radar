// 投資筆記的「操作速覽」六欄表，多數格子是「—」（作者沒給），真正的內容反而被擠成窄欄。
// 在 hast 階段改成依方向分組、一檔一張的卡片：沒給的不顯示。
const HEAD = ['標的', '方向／期間', '進場', '停利', '停損', '時間與條件'];
const TICKER = /^[A-Z]{1,5}(?:\.[A-Z]{1,2})?$/;
const LEAD = /^([A-Z]{1,5}(?:\.[A-Z]{1,2})?)(?=$|[（(])/;      // 「TSM（台積電）」也查得到數據

const KIND = { 進場: 'entry', 停利: 'target', 停損: 'stop' };
const sideOf = (side) => (/多|買|續抱/.test(side) ? 'long' : /避開|空|賣/.test(side) ? 'avoid' : 'neutral');

const el = (tagName, className, children) => ({ type: 'element', tagName, properties: { className: [className] }, children });
const text = (value) => ({ type: 'text', value });
const textOf = (node) => node.value ?? node.children?.map(textOf).join('') ?? '';
const find = (node, tag) => (node.tagName === tag ? [node] : (node.children || []).flatMap(c => find(c, tag)));
const empty = (cell) => !cell || /^[\s—–-]*$/.test(textOf(cell));

function toList(table) {
  const [head, ...rows] = find(table, 'tr').map(tr => tr.children.filter(c => c.tagName === 'th' || c.tagName === 'td'));
  if (!head || head.length !== HEAD.length || head.some((c, i) => textOf(c).trim().replace('/', '／') !== HEAD[i])) return null;
  const groups = new Map();
  for (const row of rows) {
    if (row.every(empty)) continue;
    const [side, ...span] = empty(row[1]) ? ['其他'] : textOf(row[1]).trim().split(/\s*[／/]\s*/);
    const name = textOf(row[0]).trim();
    const body = [2, 3, 4].filter(i => !empty(row[i])).map(i => el('div', `trade-line trade-${KIND[HEAD[i]]}`, [el('b', 'trade-key', [text(HEAD[i])]), el('div', 'trade-value', row[i].children)]));
    if (!empty(row[5])) body.push(el('div', 'trade-why', row[5].children));
    const slot = (className) => ({ ...el('div', className, []), properties: { className: [className], dataTicker: LEAD.exec(name)?.[1] } });
    const item = el('li', 'trade-item', [
      el('div', 'trade-name', [
        TICKER.test(name) ? el('span', 'md-ticker-ref', [text(name)]) : el('strong', 'trade-label', row[0].children),
        ...(span.length ? [el('span', 'trade-span', [text(span.join('／'))])] : []),
        slot('trade-quote'),
      ]),
      ...body,
      slot('trade-facts'),
    ]);
    if (!groups.has(side)) groups.set(side, []);
    groups.get(side).push(item);
  }
  if (!groups.size) return null;
  return el('div', 'trade-list', [el('div', 'trade-head', []), ...[...groups].map(([side, items]) =>
    el('section', `trade-group trade-${sideOf(side)}`, [el('p', 'trade-side', [el('strong', 'trade-side-name', [text(side)])]), el('ul', 'trade-items', items)]))]);
}

export default function rehypeTradeList() {
  const walk = (node) => {
    node.children?.forEach((child, i) => {
      const list = child.tagName === 'table' && toList(child);
      if (list) node.children[i] = list;
      else walk(child);
    });
  };
  return walk;
}
