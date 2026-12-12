import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { buckets, decisionChange, decisionForm, DecisionSettingsPanel, type DecisionSettings } from './decisionSettings'
import { ApiScope } from './client'
import type { Context } from './ui'
const settings: DecisionSettings = {
  provider: 'rules', revision: 3, thresholds: { question: 0.95 }, notice: 'Replies are sent to the provider.',
  notice_acknowledged_at: null, external_available: true, usage_this_month: { decisions: 0, input_tokens: 0, cost: 0 },
}
describe('decision settings', () => {
  it('keeps saved thresholds and sends only the ones filled in', () => {
    const form = decisionForm(settings)
    expect(form.thresholds).toEqual({ question: '0.95' })
    form.thresholds.spam = ' 0.8 '
    form.thresholds.bounce = ''
    expect(decisionChange(form, settings)).toEqual({ expected_revision: 3, provider: 'rules', acknowledge_notice: false, thresholds: { question: 0.95, spam: 0.8 } })
  })
  it('refuses thresholds outside 0.5 to 1 and anything that is not a plain number', () => {
    for (const bad of ['0.4', '1.1', '2', 'abc', '0.9x', '1e0', '.9', '-0.6']) {
      expect(() => decisionChange({ ...decisionForm(settings), thresholds: { interested: bad } }, settings)).toThrow(/between 0.5 and 1/)
    }
    expect(decisionChange({ ...decisionForm(settings), thresholds: { interested: '1' } }, settings).thresholds).toEqual({ interested: 1 })
  })
  it('chooses the external provider only when available and with the notice acknowledged', () => {
    const jev = { ...decisionForm(settings), provider: 'jev' as const }
    expect(() => decisionChange(jev, settings)).toThrow(/Acknowledge the data notice/)
    expect(decisionChange({ ...jev, acknowledge: true }, settings).acknowledge_notice).toBe(true)
    expect(() => decisionChange({ ...jev, acknowledge: true }, { ...settings, external_available: false })).toThrow(/not switched on|No external/)
    expect(decisionChange(jev, { ...settings, notice_acknowledged_at: '2026-12-01T00:00:00Z' }).provider).toBe('jev')
  })
  it('lists every bucket a provider can decide, never needs_person', () => {
    expect(buckets.map(([name]) => name)).toEqual(['submission', 'interested', 'reviewer_accepts', 'reviewer_declines', 'question', 'unsubscribe', 'out_of_office', 'bounce', 'complaint', 'spam'])
  })
  it('starts closed and loads nothing until opened', () => {
    const c = { scope: new ApiScope('00000000-0000-4000-8000-000000000001', 'synthetic-only'), can: () => true, revision: 0, zone: 'UTC' } as unknown as Context
    const html = renderToStaticMarkup(<DecisionSettingsPanel context={c} />)
    expect(html).toContain('Show decision settings')
    expect(html).not.toContain('Data notice')
  })
})
