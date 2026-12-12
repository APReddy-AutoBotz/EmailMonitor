import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { oauthClientInput, startMicrosoftSignIn, type Mailbox } from './mailboxes'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const row = { id: '00000000-0000-4000-8000-000000000003', connector: 'microsoft_graph', address: 'office@journal.example' } as Mailbox
function context(reply: unknown) {
  const scope = new ApiScope(org, 'synthetic-only')
  const write = vi.spyOn(scope, 'write').mockResolvedValue(reply)
  const c: Context = { scope, can: () => true, confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { c, write }
}
describe('Microsoft 365 sign-in (document 106)', () => {
  it('sends the app exactly as typed, any work account by default', () => {
    expect(oauthClientInput({ client_id: ' 0000aaaa-11bb-22cc-33dd-444444eeeeee ', directory: '', client_secret: 'synthetic-secret' }, 0)).toEqual({ provider: 'microsoft_graph', client_id: '0000aaaa-11bb-22cc-33dd-444444eeeeee', directory: 'organizations', client_secret: 'synthetic-secret', expected_revision: 0 })
    expect(oauthClientInput({ client_id: '0000aaaa-11bb', directory: 'Journal.Example', client_secret: 'synthetic-secret' }, 2).directory).toBe('journal.example')
  })
  it('refuses what the server would refuse', () => {
    expect(() => oauthClientInput({ client_id: 'short', directory: '', client_secret: 'synthetic-secret' }, 0)).toThrow('client) ID')
    expect(() => oauthClientInput({ client_id: '0000aaaa-11bb', directory: 'a b', client_secret: 'synthetic-secret' }, 0)).toThrow('tenant')
    expect(() => oauthClientInput({ client_id: '0000aaaa-11bb', directory: '', client_secret: 'short' }, 0)).toThrow('secret')
  })
  it('goes only to Microsoft', async () => {
    const good = context({ authorize_url: 'https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize?x=1' })
    const go = vi.fn()
    await startMicrosoftSignIn(good.c, row, go)
    expect(good.write).toHaveBeenCalledWith('/mailboxes/00000000-0000-4000-8000-000000000003/oauth/start', undefined)
    expect(go).toHaveBeenCalledWith('https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize?x=1')
    const bad = context({ authorize_url: 'https://login.microsoftonline.com.evil.example/x' })
    await expect(startMicrosoftSignIn(bad.c, row, go)).rejects.toThrow("Microsoft's")
    expect(go).toHaveBeenCalledTimes(1)
  })
})
