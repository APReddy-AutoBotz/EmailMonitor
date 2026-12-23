import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { InboxList, InboxScreen, inboxPaths, screenFilter, type InboxFilter } from './inbox'
import { drill, periodQuery, type Board, type Numbers } from './replies'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const box = '00000000-0000-4000-8000-0000000000b1'
const filter: InboxFilter = { mailbox_id: box, kinds: ['reply', 'other'], start: '2026-12-03T13:00:00Z', end: '2026-12-10T13:00:00Z', label: 'replies · Journal A' }
const row = { journal_id: null, journal_name: 'Journal A', mailbox_id: box, address: 'editor@journal.example', sent: 4, bounced: 1, replies: 2 } as Numbers
const board = { start: filter.start, end: filter.end, granularity: 'day', time_zone: 'Asia/Kolkata', mailboxes: [row], totals: { ...row, mailbox_id: null }, trend: [], people_shown: 'everyone', people: [] } as Board
function context(): Context {
  const scope = new ApiScope(org, 'synthetic-only')
  return { scope, can: () => true, confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: null, zone: 'UTC', revision: 0, openJob: vi.fn() } as unknown as Context
}
describe('inbox list', () => {
  it('asks once per kind, for one mailbox and period', () => {
    const paths = inboxPaths(filter)
    expect(paths).toHaveLength(2)
    const query = new URLSearchParams(paths[0].split('?')[1])
    expect(Object.fromEntries(query)).toEqual({ kind: 'reply', start: filter.start, end: filter.end, limit: '200', mailbox_id: box })
    expect(paths[1]).toContain('kind=other')
    expect(inboxPaths({ ...filter, mailbox_id: null })[0]).not.toContain('mailbox_id')
  })
  it('opens replies and bounces from dashboard numbers', () => {
    expect(drill(board, row, 'replies', 'Journal A')).toEqual(filter)
    const all = drill(board, board.totals, 'bounced', 'all mailboxes')
    expect(all.kinds).toEqual(['bounce'])
    expect(all.mailbox_id).toBeNull()
  })
  it('sends the time zone only when it is not UTC', () => {
    const now = new Date('2026-12-10T12:30:00Z')
    expect(periodQuery(7, now, 'day')).not.toContain('zone=')
    expect(decodeURIComponent(periodQuery(7, now, 'day', 'Asia/Kolkata'))).toMatch(/&zone=Asia\/Kolkata$/)
  })
  it('says what it shows and can be closed', () => {
    const html = renderToStaticMarkup(<InboxList context={context()} filter={filter} close={vi.fn()} />)
    expect(html).toContain('Messages: replies · Journal A')
    expect(html).toContain('Close messages')
  })
  it('asks for every kind in one request when no kind is chosen', () => {
    const paths = inboxPaths({ ...filter, kinds: [], mailbox_id: null })
    expect(paths).toHaveLength(1)
    expect(paths[0]).not.toContain('kind=')
  })
  it('builds the screen filter from mailbox, kind and period', () => {
    const now = new Date('2026-12-10T12:30:00Z')
    expect(screenFilter('', '', 7, now)).toEqual({ mailbox_id: null, kinds: [], start: '2026-12-03T13:00:00.000Z', end: '2026-12-10T13:00:00.000Z', label: 'all messages' })
    const bounces = screenFilter(box, 'bounce', 1, now)
    expect([bounces.mailbox_id, bounces.kinds, bounces.start, bounces.label]).toEqual([box, ['bounce'], '2026-12-09T13:00:00.000Z', 'not delivered'])
  })
  it('starts with the messages of the last 7 days', () => {
    const html = renderToStaticMarkup(<InboxScreen context={context()} />)
    expect(html).toContain('Show messages')
    expect(html).toContain('All mailboxes')
    expect(html).not.toContain('Close messages')
  })
})
