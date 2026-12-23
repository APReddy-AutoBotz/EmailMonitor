import { renderToStaticMarkup } from 'react-dom/server'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { Contacts, Exports, Wizard } from './views'
import type { Context } from './ui'
const observed = vi.hoisted(() => ({ paths: [] as (string | null)[] }))
vi.mock('./ui', async original => ({ ...await original<typeof import('./ui')>(),
  useSettledSearch: (_: unknown, value: string) => value,
  useResource: (_: unknown, path: string | null) => {
    if (path !== '/journals') observed.paths.push(path) // the journal list is not a results request
    return { loading: false, data: path === '/sources' ? [{ source_id: 'synthetic-publisher', enabled: true, execution_mode: 'fixture' }] : path?.includes('/policies') || path === '/exports' || path === '/journals' ? [] : { items: [], next_cursor: null } }
  },
}))
const context = (): Context => ({ scope: new ApiScope('00000000-0000-4000-8000-000000000001', 'fixture-only'), revision: 0, act: vi.fn(), confirm: vi.fn(), can: () => true, refresh: vi.fn(), identity: 'fixture-only', zone: 'UTC', openJob: vi.fn(), openAcceptedSelection: vi.fn(), openExportSelection: vi.fn() })
const filters = { source: 'synthetic-publisher', job: '', state: 'accepted', query: '', target: 'all' }
beforeEach(() => { observed.paths = [] })
describe('connected source selector requests', () => {
  it('binds both retained datasets to the same source and removes it only on explicit clear', () => {
    renderToStaticMarkup(<Contacts context={context()} review={false} filters={filters} />)
    const paths = observed.paths.filter((p): p is string => !!p)
    expect(paths.some(p => p.startsWith('/contacts?'))).toBe(true)
    expect(paths.some(p => p.startsWith('/article-outcomes?'))).toBe(true)
    expect(paths.every(p => new URLSearchParams(p.split('?')[1]).get('source_id') === filters.source)).toBe(true)
    observed.paths = []
    renderToStaticMarkup(<Contacts context={context()} review={false} filters={{ ...filters, source: undefined }} />)
    expect(observed.paths.every(p => !p?.includes('source_id'))).toBe(true)
  })
  it('binds both retained datasets to the chosen journal', () => {
    const journal = '00000000-0000-4000-8000-000000000007'
    renderToStaticMarkup(<Contacts context={context()} review={false} filters={{ ...filters, journal }} />)
    const paths = observed.paths.filter((p): p is string => !!p)
    expect(paths).toHaveLength(2)
    expect(paths.every(p => new URLSearchParams(p.split('?')[1]).get('journal_id') === journal)).toBe(true)
  })
  it('asks for contacts nobody has emailed only when chosen, and never for the article list', () => {
    renderToStaticMarkup(<Contacts context={context()} review={false} filters={{ ...filters, notEmailed: true }} />)
    const asked = observed.paths.filter(p => p?.includes('not_emailed'))
    expect(asked).toHaveLength(1)
    expect(asked[0]).toMatch(/^\/contacts\?.*not_emailed=true/)
    observed.paths = []
    renderToStaticMarkup(<Contacts context={context()} review={false} filters={filters} />)
    expect(observed.paths.some(p => p?.includes('not_emailed'))).toBe(false)
  })
  it('shows explicit source in export summary without carrying preview authorization', () => {
    const html = renderToStaticMarkup(<Exports context={context()} selection={filters} />)
    expect(html).toContain('Source: synthetic-publisher')
    expect(html).toContain('value="synthetic-publisher" selected=""')
    expect(html).toContain('Count contacts for this file')
    expect(html).not.toContain('Create file')
  })
  it('offers the research column layout and defaults to the standard one', () => {
    const html = renderToStaticMarkup(<Exports context={context()} />)
    expect(html).toContain('Short list (name, email, journal, DOI, status)')
    expect(html).toContain('<option value="standard" selected="">')
  })
  it('uses a catalog-backed source control while missing approval still prevents planning', () => {
    const html = renderToStaticMarkup(<Wizard context={context()} />)
    expect(observed.paths).toContain('/sources')
    expect(html).toContain('Source<select required=""')
    expect(html).toContain('Synthetic Publisher · authored fixtures')
    expect(html).toContain('disabled="">Check this search')
    expect(html).toContain('Can it be used?')
    expect(html).toContain('We do not test it all the time')
  })
})
