import { describe, expect, it } from 'vitest'
import { activityLabel, statusLabel } from './words'

describe('plain words for server names', () => {
  it('names statuses plainly and keeps the words that people already know', () => {
    expect(statusLabel('completed_partial')).toBe('partly completed')
    expect(statusLabel('policy_blocked')).toBe('not allowed by the source rules')
    for (const [value, label] of [['completed', 'completed'], ['needs_review', 'needs review'], ['no_contact', 'no contact']]) expect(statusLabel(value)).toBe(label)
  })
  it('names activities plainly and never hides one it does not know', () => {
    expect(activityLabel('job.item_terminal')).toBe('Article finished')
    expect(activityLabel('future.new_step')).toBe('future: new step')
  })
  it('never mistakes a built-in object name for a label', () => {
    expect(statusLabel('constructor')).toBe('constructor')
    expect(activityLabel('constructor')).toBe('constructor')
  })
})
