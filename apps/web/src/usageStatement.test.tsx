import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import type { Context } from './ui'
import { StatementTable, UsageStatementPanel, formatMeasure, measures, recentMonths, statementPath, type UsageStatement } from './usageStatement'
const org = '00000000-0000-4000-8000-000000000001'
function context(can: boolean): Context {
  return { scope: new ApiScope(org, 'synthetic-only'), can: () => can, confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: null, zone: 'UTC', revision: 0, openJob: vi.fn() } as unknown as Context
}
const statement: UsageStatement = {
  organization_id: org, month: '2026-12', find_jobs_created: 3, resolution_units_settled: 1250, emails_sent: 2, digests_sent: 1,
  inbound_messages: 14, external_decisions: 0, decision_input_tokens: 0, decision_provider_cost: 0.0125, active_mailboxes: 1,
  active_members: 4, billing_implemented: false,
}
describe('usage statement', () => {
  it('offers the last twelve UTC months, newest first, across a year end', () => {
    const months = recentMonths(new Date('2026-01-15T00:30:00Z'))
    expect(months).toHaveLength(12)
    expect(months.slice(0, 3)).toEqual(['2026-01', '2025-12', '2025-11'])
    expect(months[11]).toBe('2025-02')
    // The first hour of a month in UTC is still that month, whatever the browser's zone.
    expect(recentMonths(new Date('2026-12-01T00:00:00Z'), 1)).toEqual(['2026-12'])
  })
  it('asks for one exact month and refuses anything else', () => {
    expect(statementPath('2026-12')).toBe('/usage-statement?month=2026-12')
    expect(statementPath('2026-12', true)).toBe('/usage-statement.csv?month=2026-12')
    for (const bad of ['2026-13', '26-12', '2026-1', '2026-12&x=1', '']) expect(() => statementPath(bad)).toThrow()
  })
  it('shows every measure the server returns, with the cost to four places', () => {
    const html = renderToStaticMarkup(<StatementTable statement={statement} />)
    expect(measures).toHaveLength(10)
    for (const [, label] of measures) expect(html).toContain(label)
    expect(html).toContain('1,250')
    expect(formatMeasure('decision_provider_cost', 0.0125)).toBe('0.0125')
    expect(html).toContain('Usage in 2026-12')
  })
  it('is shown only with the billing.read capability', () => {
    expect(renderToStaticMarkup(<UsageStatementPanel context={context(false)} />)).toBe('')
    const html = renderToStaticMarkup(<UsageStatementPanel context={context(true)} now={new Date('2026-12-12T03:00:00Z')} />)
    expect(html).toContain('Monthly usage statement')
    expect(html).toContain('<option value="2026-12" selected="">2026-12</option>')
    expect(html).toContain('no message or contact content')
  })
})
