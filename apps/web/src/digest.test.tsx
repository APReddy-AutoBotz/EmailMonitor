import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { DigestPanel, digestChange, digestForm, sendSummary, type DigestSettings } from './digest'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const settings: DigestSettings = { enabled: false, frequency: 'daily', hour_utc: 7, mailbox_id: null, recipients: [], revision: 0 }
function context(capabilities: string[]): Context {
  return { scope: new ApiScope(org, 'synthetic-only'), can: cap => capabilities.includes(cap), confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
}
describe('manager digest settings', () => {
  it('sends recipients exactly as typed, once each, with the revision', () => {
    const form = { ...digestForm(settings), enabled: true, mailbox_id: 'm', recipients: ' Me@Example.org \nme@example.org, you@example.org' }
    expect(digestChange(form, 3)).toEqual({ expected_revision: 3, enabled: true, frequency: 'daily', hour_utc: 7, mailbox_id: 'm', recipients: ['me@example.org', 'you@example.org'] })
    expect(digestChange({ ...form, enabled: false, mailbox_id: '', recipients: '' }, 0).mailbox_id).toBeNull()
  })
  it('refuses what the server would refuse', () => {
    const form = digestForm(settings)
    expect(() => digestChange({ ...form, enabled: true }, 0)).toThrow('mailbox')
    expect(() => digestChange({ ...form, recipients: 'not an address' }, 0)).toThrow('exactly')
    expect(() => digestChange({ ...form, hour_utc: '24' }, 0)).toThrow('0 to 23')
    expect(() => digestChange({ ...form, recipients: Array.from({ length: 21 }, (_, i) => `a${i}@example.org`).join('\n') }, 0)).toThrow('20')
  })
  it('explains each send outcome', () => {
    expect(sendSummary([{ recipient: 'a@example.org', outcome: 'skipped_not_seed' }])).toContain('test addresses')
    expect(sendSummary([])).toBe('No recipients.')
  })
  it('shows only to managers and loads nothing until asked', () => {
    expect(renderToStaticMarkup(<DigestPanel context={context([])} />)).toBe('')
    expect(renderToStaticMarkup(<DigestPanel context={context(['digest.manage'])} />)).toContain('Set up the summary email')
  })
})
