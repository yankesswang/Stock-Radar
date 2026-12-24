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
})
