import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import Markdown from './Markdown'

describe('Markdown', () => {
  it('keeps numeric ranges written with ~ on the same line', () => {
    const html = renderToStaticMarkup(<Markdown>{'管理 190~195 個計畫；營收 1890~2260 萬美元'}</Markdown>)
    expect(html).toContain('190~195')
    expect(html).toContain('1890~2260')
    expect(html).not.toContain('<del>')
  })

  it('still renders ~~ as strikethrough', () => {
    expect(renderToStaticMarkup(<Markdown>{'~~作廢~~'}</Markdown>)).toContain('<del>作廢</del>')
  })

  it('英數字貼著中文的那一側留空隙，區間整段一起標', () => {
    const html = renderToStaticMarkup(<Markdown>{'降至20-30%與營收打平，從**140%**多掉到 40%。2028年的 Q3 用 H100，500億'}</Markdown>)
    expect(html).toContain('<span class="md-num md-gap-l md-gap-r">20-30%</span>')
    expect(html).toContain('<span class="md-num md-gap-l md-gap-r">140%</span>')
    expect(html).toContain('<span class="md-num">40%</span>')
    expect(html).toContain('<span class="md-gap-r">2028</span>年')
    expect(html).toContain('Q3 用 H100')
    const words = renderToStaticMarkup(<Markdown>{'從OpenAI營收看GDP4.3%'}</Markdown>)
    expect(words).toContain('<span class="md-gap-l md-gap-r">OpenAI</span>')
    expect(words).toContain('<span class="md-num">4.3%</span>')
  })
})
