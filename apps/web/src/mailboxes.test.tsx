import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { checkMailbox, mailboxInput, Mailboxes, setSchedule, storeSecret, type Mailbox, type MailboxForm, type Schedule } from './mailboxes'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const journal = '00000000-0000-4000-8000-000000000002'
const row: Mailbox = { id: '00000000-0000-4000-8000-000000000003', journal_id: journal, address: 'editor@journal.example', display_name: null, connector: 'imap_smtp', imap_host: 'imap.journal.example', smtp_host: 'smtp.journal.example', smtp_port: 587, username: 'editor', state: 'needs_secret', last_check_at: null, last_check: null, row_version: 1, secret_stored: false }
const form: MailboxForm = { journal_id: journal, address: ' Editor@Journal.Example ', connector: 'imap_smtp', imap_host: 'IMAP.journal.example', smtp_host: 'smtp.journal.example', smtp_port: '587', username: 'editor' }
function setup(capabilities: string[] = ['mailbox.manage']) {
  const scope = new ApiScope(org, 'synthetic-only'), confirm = vi.fn()
  const write = vi.spyOn(scope, 'write').mockResolvedValue(row)
  const act = vi.fn(async (_label: string, work: () => Promise<unknown>, _message?: string) => { void _message; await work() })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm, act, refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { context, write, act }
}
describe('mailboxes screen', () => {
  it('builds an IMAP/SMTP mailbox from the typed address and server names', () => {
    expect(mailboxInput(form)).toEqual({ journal_id: journal, address: 'editor@journal.example', connector: 'imap_smtp', imap_host: 'imap.journal.example', imap_port: 993, smtp_host: 'smtp.journal.example', smtp_port: 587, username: 'editor' })
    expect(mailboxInput({ ...form, connector: 'gmail' })).toEqual({ journal_id: journal, address: 'editor@journal.example', connector: 'gmail' })
    expect(() => mailboxInput({ ...form, address: 'not an address' })).toThrow('exactly')
    expect(() => mailboxInput({ ...form, imap_host: 'https://imap.journal.example' })).toThrow('server names')
    expect(() => mailboxInput({ ...form, smtp_port: '25' })).toThrow('465 or 587')
  })
  it('sends the secret once with the row revision and never in a message', async () => {
    const s = setup(); await storeSecret(s.context, row, 'synthetic-secret')
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/mailboxes/${row.id}/secret`, { secret: 'synthetic-secret', expected_revision: 1 })
    expect(JSON.stringify(s.act.mock.calls.map(call => [call[0], call[2]]))).not.toContain('synthetic-secret')
    expect(() => storeSecret(s.context, row, '')).toThrow('password')
  })
  it('runs the check with an optional DKIM selector', async () => {
    const s = setup(); await checkMailbox(s.context, row, ' Selector1 ')
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/mailboxes/${row.id}/check`, { expected_revision: 1, dkim_selector: 'selector1' })
    expect(() => checkMailbox(s.context, row, 'two words')).toThrow('selector')
  })
  it('loads nothing until asked', () => {
    const html = renderToStaticMarkup(<Mailboxes context={setup([]).context} />)
    expect(html).toContain('Show mailboxes'); expect(html).not.toContain('Add journal')
  })
  it('turns automatic checks on with revision 0, then off with the schedule revision', async () => {
    const s = setup(['schedule.manage'])
    await setSchedule(s.context, row, undefined, '10_minutes', true)
    expect(s.write).toHaveBeenLastCalledWith('/schedules', { mailbox_id: row.id, every: '10_minutes', enabled: true, expected_revision: 0 })
    expect(s.act.mock.calls[0][2]).toContain('never send campaign mail')
    const on: Schedule = { id: '00000000-0000-4000-8000-000000000004', kind: 'inbox_check', mailbox_id: row.id, every: 'hourly', enabled: true, next_due_at: null, last_run_at: null, last_outcome: null, revision: 3, updated_at: '2026-12-10T06:00:00Z' }
    await setSchedule(s.context, row, on, 'hourly', false)
    expect(s.write).toHaveBeenLastCalledWith('/schedules', { mailbox_id: row.id, every: 'hourly', enabled: false, expected_revision: 3 })
    expect(s.act.mock.calls[1][0]).toBe('Turn off automatic checks')
  })
})
