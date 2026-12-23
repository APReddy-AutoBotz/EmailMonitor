import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { askLive, liveRules, LiveRules, livePolicy, LiveSource, liveTurnedOn, moveLive, type LiveChoices } from './liveSource'
import type { Policy, Source } from './models'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001', now = Date.parse('2026-12-23T00:00:00Z')
const choices: LiveChoices = { cloud: false, articles: 200, days: 90, note: 'owner-decision-2026-12' }
const live = { source_id: 'europe-pmc-live', enabled: true, execution_mode: 'live' } as Source
const policy = (state: string): Policy => ({ ...livePolicy(choices, now), version: 3, row_version: 1, state })
function setup(capabilities = ['source.policy.manage']) {
  const scope = new ApiScope(org, 'synthetic-only'), confirm = vi.fn()
  const write = vi.spyOn(scope, 'write').mockResolvedValue({})
  const act = vi.fn(async (_label: string, work: () => Promise<unknown>) => { await work() })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm, act, refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { context, confirm, write, act }
}
describe('approving the live source', () => {
  it('asks for exactly the closed rules the server accepts', () => {
    expect(livePolicy(choices, now)).toEqual({
      execution_mode: 'live', purpose: 'academic_contact_research', allowed_hosts: ['www.ebi.ac.uk'],
      allowed_operations: ['search', 'fetch_xml', 'extract_contacts', 'retain_excerpt', 'export_contacts'],
      permission_reference: 'owner-decision-2026-12', credential_reference: null, allowed_regions: ['provider-hosted'], robots_handling: 'provider_api_terms',
      limits: { max_concurrent_requests: 1, min_request_interval_seconds: 1, max_articles_per_job: 200 },
      retention: { raw_hours: 0, excerpt_days: 30, contact_days: 90 }, export_contacts_allowed: true, valid_until: '2027-03-23T00:00:00.000Z',
    })
    expect(livePolicy({ ...choices, cloud: true }, now).allowed_hosts).toEqual(['www.ebi.ac.uk', 'pmc-oa-opendata.s3.amazonaws.com'])
    expect(() => livePolicy({ ...choices, note: 'two words' })).toThrow('note')
    for (const articles of [0, 501, 1.5, NaN]) expect(() => livePolicy({ ...choices, articles })).toThrow('500')
  })
  it('asking never approves, and replacing an approval in force needs a confirmation', () => {
    const s = setup(); askLive(s.context, undefined, choices)
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/sources/europe-pmc-live/policies', { expected_version: 0, policy: expect.objectContaining({ execution_mode: 'live' }) })
    const t = setup(); askLive(t.context, policy('approved'), choices)
    expect(t.write).not.toHaveBeenCalled(); expect(t.confirm.mock.calls[0][1]).toContain('ends now')
  })
  it('approves only after a confirmation that repeats the rules the server holds', async () => {
    const s = setup(), pending = policy('pending_review'); moveLive(s.context, pending, 'approved')
    expect(s.write).not.toHaveBeenCalled(); expect(s.confirm.mock.calls[0][1]).toContain(liveRules(pending))
    await (s.confirm.mock.calls[0][2] as () => Promise<unknown>)()
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/sources/europe-pmc-live/policy-state', { expected_version: 3, expected_revision: 1, state: 'approved' })
    expect(() => moveLive(s.context, policy('approved'), 'approved')).toThrow('new rules')
    expect(() => moveLive(s.context, policy('expired'), 'revoked')).toThrow('ended')
  })
  it('shows the buttons only to a role that may use them', () => {
    const page = (caps: string[], state: string) => renderToStaticMarkup(<LiveRules c={setup(caps).context} policies={[policy(state)]} />)
    expect(page(['source.policy.manage'], 'pending_review')).toContain('Approve these rules')
    expect(page(['source.policy.manage'], 'approved')).not.toContain('Approve these rules')
    expect(page(['source.policy.manage'], 'approved')).toContain('Change or renew')
    expect(page(['publisher_host.approve'], 'pending_review')).not.toMatch(/<button|<form/)
    expect(page([], 'approved')).toContain('Only an owner or a data steward')
  })
  it('offers nothing while the server has not turned the source on', () => {
    expect(liveTurnedOn([{ ...live, enabled: false }, { source_id: 'synthetic-publisher', enabled: true, execution_mode: 'fixture' }])).toBe(false)
    expect(renderToStaticMarkup(<LiveSource context={setup().context} sources={[]} />)).not.toContain('<button')
    expect(renderToStaticMarkup(<LiveSource context={setup().context} sources={[live]} />)).toContain('Show the approval')
  })
})
