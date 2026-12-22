import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { duration, GoalPanel, goalOptions, type GoalProgress } from './goal'
import type { Progress } from './models'
const org = 'org-a', job = 'job-a'
const progress: Progress = { organization_id: org, job_id: job, revision: 4, generation: 1, state: 'running', discovery_pages: 1, source_reported_total: null, unique_articles: 3, duplicates: 0, discovery_complete: true, completeness: 'partial', discovery_stop_reason: 'pagination_committed', counts: { discovered: 3, pending: 1, active: 1, retry_wait: 0, terminal: 1, by_outcome: {} }, accepted_associations: 1, review_needed_associations: 0, progress_percent: 33, last_sequence: 4 }
const value: GoalProgress = { view_version: 'goal-progress-v1', organization_id: org, job_id: job, state: 'running', revision: 4, generation: 1, target_contacts: 100, time_budget_minutes: 30, contacts_found: 25, articles_examined: 40, yield_percent: 62, elapsed_seconds: 300, eta_seconds: 900, stop_reason: null, contacts_basis: 'accepted_and_review_needed_associations', elapsed_includes_pauses: true }
const render = (data: GoalProgress, current = progress) => renderToStaticMarkup(<GoalPanel resource={{ data, loading: false }} organization={org} job={job} progress={{ data: current, loading: false }} />)
describe('goal-driven job fields and progress', () => {
  it('omits blank goal fields and refuses out-of-range values', () => {
    expect(goalOptions('', ' ')).toEqual({})
    expect(goalOptions('100', '30')).toEqual({ target_contacts: 100, time_budget_minutes: 30 })
    expect(goalOptions('100', '', true)).toEqual({ target_contacts: 100, count_new_contacts_only: true })
    expect(goalOptions('', '30', true)).toEqual({ time_budget_minutes: 30 })
    for (const [contacts, minutes] of [['0', ''], ['10001', ''], ['', '1441'], ['1.5', ''], ['-3', ''], ['abc', '']]) expect(() => goalOptions(contacts, minutes)).toThrow('whole number')
  })
  it('shows contacts, articles, yield, elapsed and estimate', () => {
    const html = render(value)
    for (const text of ['Contacts found of 100', '40', '62%', '5 min 0 s', '15 min 0 s', '100 contacts or 30 minutes']) expect(html).toContain(text)
  })
  it('names the stop reason and hides a mismatched view', () => {
    expect(render({ ...value, stop_reason: 'target_reached', eta_seconds: null })).toContain('Target number of contacts reached')
    expect(render(value, { ...progress, revision: 5 })).toContain('could not load your goal')
    expect(render({ ...value, target_contacts: null, time_budget_minutes: null })).toContain('You set no goal')
  })
  it('formats durations without inventing values', () => {
    expect(duration(null)).toBe('Unknown'); expect(duration(-1)).toBe('Unknown'); expect(duration(3725)).toBe('1 h 2 min'); expect(duration(9)).toBe('9 s')
  })
})
