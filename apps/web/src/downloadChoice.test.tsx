import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { DownloadChoiceField, choiceOptions, dayIn, dayStart, nextDay } from './downloadChoice'
describe('download choice', () => {
  it('starts days in the organization time zone, also when the clocks change', () => {
    expect(dayStart('2026-12-22', 'UTC')).toBe('2026-12-22T00:00:00.000Z')
    expect(dayStart('2026-12-22', 'Asia/Kolkata')).toBe('2026-12-21T18:30:00.000Z')
    expect(dayStart('2026-03-29', 'Europe/London')).toBe('2026-03-29T00:00:00.000Z')
    expect(dayStart('2026-03-30', 'Europe/London')).toBe('2026-03-29T23:00:00.000Z')
    expect(dayStart('2026-11-02', 'America/New_York')).toBe('2026-11-02T05:00:00.000Z')
    expect(dayIn(new Date('2026-12-21T19:00:00Z'), 'Asia/Kolkata')).toBe('2026-12-22')
    expect(nextDay('2026-12-31')).toBe('2027-01-01')
  })
  it('turns each choice into server options and clears the others', () => {
    const now = new Date('2026-12-22T10:00:00Z')
    expect(choiceOptions('everything', 'UTC')).toEqual({ new_contacts_only: undefined, found_from: undefined, found_to: undefined })
    expect(choiceOptions('new', 'UTC')).toEqual({ new_contacts_only: true, found_from: undefined, found_to: undefined })
    expect(choiceOptions('today', 'UTC', '', '', now)?.found_from).toBe('2026-12-22T00:00:00.000Z')
    // The last day is included, so the range ends when the next day starts.
    expect(choiceOptions('dates', 'UTC', '2026-12-20', '2026-12-21')).toMatchObject({ found_from: '2026-12-20T00:00:00.000Z', found_to: '2026-12-22T00:00:00.000Z' })
  })
  it('refuses incomplete or reversed dates', () => {
    expect(choiceOptions('dates', 'UTC', '2026-12-20', '')).toBeUndefined()
    expect(choiceOptions('dates', 'UTC', '2026-12-22', '2026-12-20')).toBeUndefined()
  })
  it('offers the four choices', () => {
    const html = renderToStaticMarkup(<DownloadChoiceField zone="UTC" change={vi.fn()} />)
    for (const label of ['Everything', 'Only new contacts (not in an earlier file)', 'Found today', 'Choose dates']) expect(html).toContain(label)
  })
})
