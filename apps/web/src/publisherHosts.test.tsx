import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { approveHost, hostInput, PublisherHosts, referenceInput, requestHost, revokeHost, type PublisherHost } from './publisherHosts'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const row: PublisherHost = { id: '00000000-0000-4000-8000-000000000002', organization_id: org, host: 'bg.copernicus.org', state: 'requested', requested_at: '2026-12-09T00:00:00Z', approved_at: null, approval_reference: null, revoked_at: null, row_version: 1 }
function setup(capabilities: string[] = ['source.acquire', 'publisher_host.approve']) {
  const scope = new ApiScope(org, 'synthetic-only'), confirm = vi.fn()
  const write = vi.spyOn(scope, 'write').mockResolvedValue(row)
  const act = vi.fn(async (_label: string, work: () => Promise<unknown>) => { await work() })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm, act, refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { context, confirm, write, act }
}
describe('publisher host approvals screen', () => {
  it('accepts only exact lower-case host names', () => {
    expect(hostInput(' BG.Copernicus.org ')).toBe('bg.copernicus.org')
    for (const bad of ['', 'https://bg.copernicus.org', 'bg.copernicus.org/path', '*.copernicus.org', 'bg.copernicus.org:443', 'localhost', 'a b.org']) expect(hostInput(bad)).toBeUndefined()
  })
  it('accepts only bounded approval references', () => {
    expect(referenceInput(' owner-2026-12-09 ')).toBe('owner-2026-12-09')
    for (const bad of ['', 'has space', 'x'.repeat(101), 'semi;colon']) expect(referenceInput(bad)).toBeUndefined()
  })
  it('requests the normalised host for the active organization only', async () => {
    const s = setup(); await requestHost(s.context, ' BG.copernicus.org ')
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/publisher-hosts', { host: 'bg.copernicus.org' })
    expect(() => requestHost(s.context, 'https://evil.example/')).toThrow('exact website'); expect(s.write).toHaveBeenCalledOnce()
  })
  it('approves only after confirmation, with the row revision and reference', async () => {
    const s = setup(); approveHost(s.context, row, 'owner-ok')
    expect(s.write).not.toHaveBeenCalled(); expect(s.confirm.mock.calls[0][1]).toContain('bg.copernicus.org')
    await (s.confirm.mock.calls[0][2] as () => Promise<unknown>)()
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/publisher-hosts/' + row.id + '/approve', { reference: 'owner-ok', expected_revision: 1 })
    expect(() => approveHost(s.context, row, 'bad reference')).toThrow('note')
    expect(() => approveHost(s.context, { ...row, state: 'approved' }, 'ok')).toThrow('pending')
  })
  it('revokes only after confirmation and never twice', async () => {
    const s = setup(); revokeHost(s.context, { ...row, state: 'approved', row_version: 2 })
    expect(s.confirm.mock.calls[0][1]).toContain('final')
    await (s.confirm.mock.calls[0][2] as () => Promise<unknown>)()
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/publisher-hosts/' + row.id + '/revoke', { expected_revision: 2 })
    expect(() => revokeHost(s.context, { ...row, state: 'revoked' })).toThrow('Already')
  })
  it('hides the request form from roles that cannot request hosts', () => {
    const html = renderToStaticMarkup(<PublisherHosts context={setup([]).context} />)
    expect(html).toContain('cannot ask for a website'); expect(html).not.toContain('Ask for approval')
    expect(html).toContain('does not change what the server allows')
  })
  it('makes no request until the list is opened', () => {
    const s = setup(), read = vi.spyOn(s.context.scope, 'request')
    const html = renderToStaticMarkup(<PublisherHosts context={s.context} />)
    expect(html).toContain('Show websites'); expect(html).not.toContain('<table')
    expect(read).not.toHaveBeenCalled()
  })
})
