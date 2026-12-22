import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import type { Context } from './ui'
import { Home } from './home'
import { ResearchInputHelp, Wizard } from './views'

function context(): Context {
  return {
    scope: new ApiScope('00000000-0000-0000-0000-000000000001', 'test-only'),
    revision: 0, refresh: vi.fn(), act: vi.fn(), confirm: vi.fn(), can: () => false,
    identity: 'test-only', zone: 'UTC', openJob: vi.fn(),
  }
}

describe('bounded synthetic input help', () => {
  it('distinguishes exact static and controlled keywords without promising arbitrary search', () => {
    const markup = renderToStaticMarkup(<ResearchInputHelp mode="keyword" />)
    expect(markup).toContain('Myocardial Infarction (sample pages)')
    expect(markup).toContain('Controlled provider journey (sample XML articles)')
    expect(markup).toContain('Other topics find nothing there')
    expect(markup).not.toContain('supports exactly Myocardial Infarction')
  })

  it('shows durable synthetic DOI/PII URLs and preserves unsupported-input boundaries', () => {
    const markup = renderToStaticMarkup(<ResearchInputHelp mode="url" />)
    for (const route of ['provider-doi.xml', 'provider-pii.xml']) {
      expect(markup).toContain('https://synthetic.publisher.example/' + route)
    }
    expect(markup).toContain('Bare DOI links and provider API links do not work')
    expect(markup).toContain('A homepage is too wide')
    expect(markup).toContain('websites we do not know are not searched')
    expect(markup).not.toContain('six authored publisher routes')
    expect(markup).not.toContain('href=')
  })

  it('renders policy and worker prerequisites without enabling acquisition for denied roles', () => {
    const c = context()
    const markup = renderToStaticMarkup(<Wizard context={c} />)
    expect(markup).toContain('Controlled provider journey (sample XML articles)')
    expect(markup).toContain('Every search is checked first, and the source must be approved')
    expect(markup).toContain('Sample XML articles need their own approval under “Where we can search”')
    expect(markup).toContain('a separate reader; the standard one refuses them')
    expect(markup).toContain('A first author is never given the corresponding author’s address')
    expect(markup).toContain('<button type="submit" disabled="">Check this search</button>')
    for (const limit of ['Read PDFs from websites (not available)', 'Read scanned pages (not available)', 'Search the wider web (not available)']) expect(markup).toContain(limit)
    expect(markup).toContain('Open sample pages that need a browser')
    expect(markup).toContain('the standard one does not open them')
    expect(markup).toContain('Choosing this does not turn on live websites')
    expect(c.act).not.toHaveBeenCalled()
  })

  it('keeps Home limits consistent with the controlled catalog-only inputs', () => {
    const markup = renderToStaticMarkup(<Home context={context()} navigate={vi.fn()} />)
    expect(markup).toContain('built-in sample pages from one made-up publisher')
    expect(markup).toContain('only when someone approves that sample source separately and the matching worker is installed; the standard worker refuses them')
    expect(markup).toContain('cannot open live publisher websites, other DOI or provider links, or live PDFs')
    expect(markup).toContain('It does not mean the mailbox still works, that the same person was matched across articles, or that you may email them')
    expect(markup).not.toContain('PDF/DOI acquisition')
  })
})
