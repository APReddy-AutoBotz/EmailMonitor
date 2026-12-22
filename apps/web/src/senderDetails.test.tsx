import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { liveStatus, senderChange, SenderDetails } from './senderDetails'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
function context(capabilities: string[]): Context {
  return { scope: new ApiScope(org, 'synthetic-only'), can: cap => capabilities.includes(cap), confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
}
describe('sender details (D6)', () => {
  it('cleans the address lines as the server does and sends the revision', () => {
    expect(senderChange({ legal_name: ' Example Journals Ltd ', postal_address: ' 1 Example Street \r\n\r\nExample Town EX1 2MP ' }, 2)).toEqual({ expected_revision: 2, legal_name: 'Example Journals Ltd', postal_address: '1 Example Street\nExample Town EX1 2MP' })
  })
  it('refuses what the server would refuse', () => {
    expect(() => senderChange({ legal_name: 'Example\nBcc: x', postal_address: '1 Example Street' }, 0)).toThrow('one line')
    expect(() => senderChange({ legal_name: 'Example Ltd', postal_address: 'Nowhere' }, 0)).toThrow('postal address')
  })
  it('says plainly whether the tenant is live', () => {
    const off = { legal_name: null, postal_address: null, revision: 0, live: false, live_at: null }
    expect(renderToStaticMarkup(<p>{liveStatus(off, 'UTC')}</p>)).toContain('only to your own test addresses')
    expect(renderToStaticMarkup(<p>{liveStatus({ ...off, live: true, live_at: '2026-12-12T09:00:00Z' }, 'UTC')}</p>)).toContain('Live since')
  })
  it('renders for every member', () => {
    expect(renderToStaticMarkup(<SenderDetails context={context([])} />)).toContain('Who the emails come from')
  })
})
