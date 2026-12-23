import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { recontactChange, RecontactSetting, recontactStatus } from './recontactRule'
import type { Context } from './ui'

describe('days before writing to the same person again', () => {
  it('sends a whole number of days with the revision', () => {
    expect(recontactChange(' 45 ', 2)).toEqual({ expected_revision: 2, days: 45 })
    expect(recontactChange('0', 0)).toEqual({ expected_revision: 0, days: 0 })
    for (const value of ['', '-1', '366', '1.5', 'ten', '1e2']) expect(() => recontactChange(value, 0)).toThrow('0 to 365')
  })
  it('says what the number means, also when the rule is off', () => {
    expect(recontactStatus(45)).toContain('again for 45 days')
    expect(recontactStatus(1)).toContain('again for 1 day.')
    expect(recontactStatus(0)).toContain('Switched off')
  })
  it('asks the server only after the person opens it', () => {
    const scope = new ApiScope('00000000-0000-4000-8000-000000000001', 'synthetic-only'), request = vi.spyOn(scope, 'request')
    const context: Context = { scope, can: () => true, confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
    expect(renderToStaticMarkup(<RecontactSetting context={context} />)).toContain('Show days to wait')
    expect(request).not.toHaveBeenCalled()
  })
})
