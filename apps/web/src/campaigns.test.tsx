import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { approveCampaign, Campaigns, changeCampaign, seedInput, sendNext, type Campaign } from './campaigns'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const row: Campaign = { id: '00000000-0000-4000-8000-000000000002', name: 'Seed test', template_id: 't', template_version: 3, mailbox_id: 'm', state: 'draft', daily_cap: 100, min_gap_seconds: 45, window_start: 9, window_end: 17, time_zone: 'UTC', created_at: '2026-12-09T00:00:00Z', approved_at: null, row_version: 1, counts: { pending: 2 } }
function setup(capabilities: string[] = ['campaign.run', 'campaign.approve'], reply: unknown = row) {
  const scope = new ApiScope(org, 'synthetic-only'), confirm = vi.fn(), refresh = vi.fn()
  const write = vi.spyOn(scope, 'write').mockResolvedValue(reply)
  const act = vi.fn(async (_label: string, work: () => Promise<unknown>) => { await work() })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm, act, refresh, identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { context, confirm, write, refresh }
}
describe('campaigns screen', () => {
  it('approves only after confirmation that names the template version and contacts', async () => {
    const s = setup(); approveCampaign(s.context, row)
    expect(s.write).not.toHaveBeenCalled(); expect(s.confirm.mock.calls[0][1]).toContain('template version 3 for 2 contacts')
    await (s.confirm.mock.calls[0][2] as () => Promise<unknown>)()
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/campaigns/${row.id}/approve`, { expected_revision: 1 })
  })
  it('pauses with the row revision and explains each send outcome', async () => {
    const s = setup(); await changeCampaign(s.context, { ...row, state: 'approved', row_version: 2 }, 'pause')
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/campaigns/${row.id}/pause`, { expected_revision: 2 })
    const t = setup(undefined, { outcome: 'skipped_not_seed' })
    expect(await sendNext(t.context, row)).toContain('test-only'); expect(t.refresh).toHaveBeenCalled()
  })
  it('accepts a seed address only as typed', () => {
    expect(seedInput(' Me@Example.org ')).toBe('me@example.org')
    expect(() => seedInput('me at example')).toThrow('exactly')
  })
  it('loads nothing until asked', () => {
    expect(renderToStaticMarkup(<Campaigns context={setup().context} />)).toContain('Show campaigns')
  })
})
