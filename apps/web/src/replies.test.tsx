import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { AttentionQueue, changeItem, duration, periodQuery, PersonFigures, rate, ReplyDashboard, type Item } from './replies'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const me = '00000000-0000-4000-8000-0000000000aa'
const item: Item = { id: '00000000-0000-4000-8000-000000000002', inbound_message_id: 'm', mailbox_id: 'b', journal_id: 'j', subject: 'Re: call for papers', from_address: 'a@x.example', received_at: '2026-12-10T12:00:00Z', bucket: 'needs_person', suggested_bucket: 'question', status: 'open', assignee_id: null, opened_at: '2026-12-10T12:01:00Z', first_response_at: null, revision: 3, age_seconds: 7200 }
function setup(capabilities: string[] = ['inbox.check']) {
  const scope = new ApiScope(org, 'synthetic-only')
  const write = vi.spyOn(scope, 'write').mockResolvedValue(item)
  const act = vi.fn(async (_label: string, work: () => Promise<unknown>) => { await work() })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm: vi.fn(), act, refresh: vi.fn(), identity: me, zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { context, write, act }
}
describe('replies screen', () => {
  it('builds an hour-aligned period ending now', () => {
    const query = periodQuery(7, new Date('2026-12-10T12:30:00Z'), 'day')
    expect(decodeURIComponent(query)).toBe('?start=2026-12-03T13:00:00.000Z&end=2026-12-10T13:00:00.000Z&granularity=day')
  })
  it('formats durations and rates', () => {
    expect([duration(null), duration(600), duration(7200), duration(259200)]).toEqual(['—', '10 min', '2 h', '3 days'])
    expect([rate(null), rate(0.5)]).toEqual(['—', '50.0%'])
  })
  it('assigns and marks with the item revision', async () => {
    const s = setup()
    await changeItem(s.context, item, 'open', me)
    expect(s.write).toHaveBeenLastCalledWith(`/attention/${item.id}`, { expected_revision: 3, status: 'open', assignee_id: me })
    await changeItem(s.context, item, 'replied', null)
    expect(s.act.mock.calls[1][0]).toBe('Mark as answered')
  })
  it('shows figures for each person and never hides who is unknown', () => {
    const c = setup().context, row = { sent: 10, bounced: 1, replies: 6, reply_rate: 0.6, buckets: { submission: 2, question: 1, interested: 1, needs_person: 1, undecided: 1 } }
    const other = '00000000-0000-4000-8000-0000000000bb'
    const html = renderToStaticMarkup(<PersonFigures c={c} board={{ people_shown: 'everyone', people: [{ ...row, identity_id: me, name: 'Ada' }, { ...row, identity_id: other, name: null }, { ...row, identity_id: null, name: null, sent: 0, reply_rate: null }] }} />)
    expect(html).toContain('Ada (you)</th><td>10</td><td>1</td><td>6</td><td>60.0%</td><td>2</td><td>1</td><td>1</td><td>2</td>')
    expect(html).toContain(`Someone without a name<br/><small>${other}</small>`)
    expect(html).toContain('Sender not recorded</th><td>0</td>')
    expect(html).toContain('before the app kept track')
  })
  it('tells a person without the overview that they see only themselves', () => {
    const c = setup().context
    const html = renderToStaticMarkup(<PersonFigures c={c} board={{ people_shown: 'own', people: [] }} />)
    expect(html).toContain('Your own numbers')
    expect(html).toContain('You sent no emails and got no replies')
    expect(html).not.toContain('Sender not recorded')
  })
  it('opens with the replies to answer and keeps the numbers closed', () => {
    const s = setup()
    expect(renderToStaticMarkup(<ReplyDashboard context={s.context} />)).toContain('Show the numbers')
    expect(renderToStaticMarkup(<AttentionQueue context={s.context} />)).toContain('Waiting for an answer')
  })
})
