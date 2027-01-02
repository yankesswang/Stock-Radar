import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { Router } from 'wouter'
import Markdown from './Markdown'

const HEAD = '| 標的 | 方向／期間 | 進場 | 停利 | 停損 | 時間與條件 |\n|---|---|---|---|---|---|\n'
const render = (md) => renderToStaticMarkup(<Router ssrPath="/"><Markdown>{md}</Markdown></Router>)

describe('操作速覽清單', () => {
  it('依方向分組，沒給的格子不顯示，內容一項不漏', () => {
    const html = render(HEAD
      + '| LMT | 做多／短線 | 錯殺時考慮 | 3/19 以前 | — | 補庫存 |\n'
      + '| BE | 避開／短線 | 現在先不進場 | — | — | 德州政策 |\n'
      + '| **2454 發哥** | 做多 | — | — | 跌破 20% | — |')
    expect(html).not.toContain('<table')
    expect(html).not.toContain('—')
    expect(html.match(/trade-group/g)).toHaveLength(2)
    expect(html.indexOf('2454')).toBeLessThan(html.indexOf('避開'))
    for (const s of ['錯殺時考慮', '3/19', '補庫存', '現在先不進場', '德州政策', '跌破', '20%', '短線']) expect(html).toContain(s)
    expect(html).toContain('href="/stock/LMT"')
  })

  it('其他表格照舊', () => {
    expect(render('| 標的 | 進場 | 停損 |\n|---|---|---|\n| LMT | 100 | — |')).toContain('<table')
  })
})
