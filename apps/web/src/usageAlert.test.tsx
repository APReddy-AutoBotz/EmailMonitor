import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { ApiScope } from './client'
import type { Context } from './ui'
import { UsageAlert, UsageAlertBanner, nextReset, usageLevel } from './usageAlert'
const counts = (settled: number, reserved: number, limit: number) => ({ settled_resolution_units: settled, reserved_resolution_units: reserved, monthly_unit_limit: limit, period_start: '2026-12-01' })
describe('usage alert', () => {
  it('counts reserved and settled units against the allowance', () => {
    expect(usageLevel(counts(0, 0, 5000))).toBe('ok')
    expect(usageLevel(counts(3000, 999, 5000))).toBe('ok')
    expect(usageLevel(counts(3000, 1000, 5000))).toBe('near')
    expect(usageLevel(counts(4999, 0, 5000))).toBe('near')
    expect(usageLevel(counts(4000, 1000, 5000))).toBe('exhausted')
    expect(usageLevel(counts(0, 0, 0))).toBe('none')
  })
  it('resets on the first day of the next UTC month, across a year end', () => {
    expect(nextReset('2026-12-01')).toBe('2027-01-01')
    expect(nextReset('2026-02-01')).toBe('2026-03-01')
    expect(nextReset('not a date')).toBe('the start of next month')
  })
  it('shows nothing below 80% and a warning or an alert above it', () => {
    expect(renderToStaticMarkup(<UsageAlertBanner usage={counts(100, 0, 5000)} />)).toBe('')
    const near = renderToStaticMarkup(<UsageAlertBanner usage={counts(4100, 150, 5000)} />)
    expect(near).toContain('role="status"')
    expect(near).toContain('85% of the articles for this month are used (4,250 of 5,000 articles)')
    expect(near).toContain('2027-01-01')
    const used = renderToStaticMarkup(<UsageAlertBanner usage={counts(5000, 0, 5000)} />)
    expect(used).toContain('role="alert"')
    expect(used).toContain('reached its limit of articles for this month (5,000 of 5,000 articles)')
    expect(renderToStaticMarkup(<UsageAlertBanner usage={counts(0, 0, 0)} />)).toContain('monthly limit is 0')
  })
  it('shows nothing while the counts load', () => {
    const c = { scope: new ApiScope('00000000-0000-4000-8000-000000000001', 'synthetic-only'), can: () => true, revision: 0 } as unknown as Context
    expect(renderToStaticMarkup(<UsageAlert context={c} />)).toBe('')
  })
})
