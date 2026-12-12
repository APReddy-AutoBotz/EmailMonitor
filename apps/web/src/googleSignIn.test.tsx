import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { googleClientInput, startGoogleSignIn, type Mailbox } from './mailboxes'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const row = { id: '00000000-0000-4000-8000-000000000004', connector: 'gmail', address: 'editor@gmail-journal.example' } as Mailbox
function context(reply: unknown) {
  const scope = new ApiScope(org, 'synthetic-only')
  const write = vi.spyOn(scope, 'write').mockResolvedValue(reply)
  const c: Context = { scope, can: () => true, confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { c, write }
}
describe('Gmail sign-in (decision D5, option A)', () => {
  it('sends the tenant\'s own Google app as typed', () => {
    expect(googleClientInput({ client_id: ' 1234-abc.apps.googleusercontent.com ', client_secret: 'synthetic-secret' }, 1)).toEqual({ provider: 'gmail', client_id: '1234-abc.apps.googleusercontent.com', client_secret: 'synthetic-secret', expected_revision: 1 })
  })
  it('refuses what is not a Google client', () => {
    expect(() => googleClientInput({ client_id: '0000aaaa-11bb-22cc', client_secret: 'synthetic-secret' }, 0)).toThrow('googleusercontent')
    expect(() => googleClientInput({ client_id: '1234-abc.apps.googleusercontent.com', client_secret: 'short' }, 0)).toThrow('secret')
  })
  it('goes only to Google', async () => {
    const good = context({ authorize_url: 'https://accounts.google.com/o/oauth2/v2/auth?x=1' })
    const go = vi.fn()
    await startGoogleSignIn(good.c, row, go)
    expect(good.write).toHaveBeenCalledWith('/mailboxes/00000000-0000-4000-8000-000000000004/oauth/start', undefined)
    expect(go).toHaveBeenCalledWith('https://accounts.google.com/o/oauth2/v2/auth?x=1')
    const bad = context({ authorize_url: 'https://accounts.google.com.evil.example/o/oauth2/x' })
    await expect(startGoogleSignIn(bad.c, row, go)).rejects.toThrow("Google's")
    expect(go).toHaveBeenCalledTimes(1)
  })
})
