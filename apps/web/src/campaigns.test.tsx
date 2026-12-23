import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { approveCampaign, campaignInput, Campaigns, changeCampaign, contactsPath, emptyCampaignForm, recipientCounts, RecipientTable, seedInput, sendNext, type Campaign } from './campaigns'
import type { Contact } from './models'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const row: Campaign = { id: '00000000-0000-4000-8000-000000000002', name: 'Seed test', template_id: 't', template_version: 3, mailbox_id: 'm', state: 'draft', daily_cap: 100, min_gap_seconds: 45, window_start: 9, window_end: 17, time_zone: 'UTC', created_at: '2026-12-09T00:00:00Z', approved_at: null, row_version: 1, warm_up: false, counts: { pending: 2 } }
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
    expect(s.write).not.toHaveBeenCalled(); expect(s.confirm.mock.calls[0][1]).toContain('message version 3 for 2 contacts')
    await (s.confirm.mock.calls[0][2] as () => Promise<unknown>)()
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/campaigns/${row.id}/approve`, { expected_revision: 1 })
  })
  it('pauses with the row revision and explains each send outcome', async () => {
    const s = setup(); await changeCampaign(s.context, { ...row, state: 'approved', row_version: 2 }, 'pause')
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/campaigns/${row.id}/pause`, { expected_revision: 2 })
    const t = setup(undefined, { outcome: 'skipped_not_seed' })
    expect(await sendNext(t.context, row)).toContain('test addresses'); expect(t.refresh).toHaveBeenCalled()
  })
  it('accepts a seed address only as typed', () => {
    expect(seedInput(' Me@Example.org ')).toBe('me@example.org')
    expect(() => seedInput('me at example')).toThrow('exactly')
  })
  it('builds a campaign only from accepted contacts chosen by id', () => {
    const contact = { batch_id: 'b1', association_id: 'a1', state: 'accepted', raw_address: 'x@example.org', normalized_address: 'x@example.org' } as Contact
    const form = { ...emptyCampaignForm, name: ' First ', template_id: 't', mailbox_id: 'm', warm_up: true }
    expect(campaignInput(form, [contact])).toEqual({ name: 'First', template_id: 't', mailbox_id: 'm', recipients: [{ batch_id: 'b1', association_id: 'a1' }], daily_cap: 100, min_gap_seconds: 45, window_start: 9, window_end: 17, time_zone: 'UTC', warm_up: true })
    expect(() => campaignInput(form, [])).toThrow('at least one')
    expect(() => campaignInput(form, [{ ...contact, state: 'needs_review' }])).toThrow('confirmed')
    expect(() => campaignInput({ ...form, template_id: '' }, [contact])).toThrow('message')
    expect(() => campaignInput({ ...form, daily_cap: '0' }, [contact])).toThrow('Most messages a day')
    expect(() => campaignInput({ ...form, window_start: '17', window_end: '9' }, [contact])).toThrow('end after')
    expect(contactsPath(' 00000000-0000-4000-8000-000000000009 ')).toContain('state=accepted')
    expect(contactsPath('00000000-0000-4000-8000-000000000009')).toContain('job_id=00000000-0000-4000-8000-000000000009')
  })
  it('explains the warm-up refusal', async () => {
    const t = setup(undefined, { outcome: 'warm_up_cap_reached' })
    expect(await sendNext(t.context, row)).toContain('new mailbox')
  })
  it('lists campaigns at once and keeps the form closed', () => {
    const html = renderToStaticMarkup(<Campaigns context={setup().context} />)
    expect(html).toContain('New campaign'); expect(html).not.toContain('Save campaign for approval'); expect(html).toContain('must approve it first')
    expect(renderToStaticMarkup(<Campaigns context={setup([]).context} />)).not.toContain('New campaign')
  })
  it('says the counts in plain words', () => {
    expect(recipientCounts({ pending: 2, skipped_suppressed: 1 })).toBe('2 waiting, 1 skipped (do not contact)')
    expect(recipientCounts({ skipped_recent: 2 })).toBe('2 skipped (your company emailed this person recently)')
  })
  it('explains why a person was or would be skipped', async () => {
    const t = setup(undefined, { outcome: 'skipped_recent' })
    expect(await sendNext(t.context, row)).toContain('emailed this person recently')
    const person = { association_id: 'a', batch_id: 'b', address: 'x@example.org', state: 'pending', sent_at: null }
    const html = renderToStaticMarkup(<RecipientTable zone="UTC" rows={[{ ...person, recent_contact: { sent_at: '2026-12-20T09:00:00Z', campaign: 'Vaccine authors', journal: 'Demo Journal' } }, { ...person, association_id: 'c', recent_contact: null }]} />)
    expect(renderToStaticMarkup(<RecipientTable zone="UTC" me="p1" people={[{ identity_id: 'p2', role: 'operator', status: 'active', name: 'Sample Colleague', name_revision: 1 }]} rows={[{ ...person, state: 'sent', sent_at: '2026-12-20T09:00:00Z', sent_by: 'p2' }]} />)).toContain('by Sample Colleague')
    expect(html).toContain('Would be skipped now: Demo Journal emailed this person'); expect(html).toContain('Vaccine authors'); expect(html).toContain('<td>—</td>')
  })
})
