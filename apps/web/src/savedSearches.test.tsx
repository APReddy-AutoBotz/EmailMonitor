import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { runSearch, SavedSearches, saveSearch, type SavedSearch } from './savedSearches'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const row: SavedSearch = { id: '00000000-0000-4000-8000-000000000002', organization_id: org, name: 'Cardiology', request: {}, schedule: 'weekly', state: 'active', created_at: '2026-12-09T00:00:00Z', last_run_at: null, last_job_id: null, next_run_at: '2026-12-16T00:00:00Z', row_version: 1 }
function setup(capabilities = ['source.acquire']) {
  const scope = new ApiScope(org, 'synthetic-only'), openJob = vi.fn()
  const write = vi.spyOn(scope, 'write').mockResolvedValue({ job_id: 'job-1', since: null })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm: vi.fn(), act: vi.fn(async (_l: string, work: () => Promise<unknown>) => { await work() }), refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob }
  return { context, write, openJob }
}
describe('saved searches', () => {
  it('saves the current keyword request under a trimmed name', async () => {
    const s = setup(), request = { schema_version: '1.0' }
    await saveSearch(s.context, '  Cardiology ', 'weekly', () => request)
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/saved-searches', { name: 'Cardiology', request, schedule: 'weekly' })
    expect(() => saveSearch(s.context, ' ', 'none', () => request)).toThrow('name')
    expect(() => saveSearch(s.context, 'x', 'none', undefined)).toThrow('keyword')
  })
  it('runs a saved search and opens the new draft job', async () => {
    const s = setup(); await runSearch(s.context, row)
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/saved-searches/' + row.id + '/run', undefined)
    expect(s.openJob).toHaveBeenCalledWith('job-1')
  })
  it('offers saving only to roles that may acquire sources', () => {
    expect(renderToStaticMarkup(<SavedSearches context={setup().context} current={() => ({})} />)).toContain('Save this search')
    expect(renderToStaticMarkup(<SavedSearches context={setup([]).context} />)).not.toContain('Save this search')
  })
  it('makes no request until the list is opened', () => {
    const s = setup(), read = vi.spyOn(s.context.scope, 'request')
    const html = renderToStaticMarkup(<SavedSearches context={s.context} current={() => ({})} />)
    expect(html).toContain('Show saved searches')
    expect(html).not.toContain('<table')
    expect(read).not.toHaveBeenCalled()
  })
})
