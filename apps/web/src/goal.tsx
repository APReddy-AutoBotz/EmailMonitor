import type { ApiScope } from './client'
import type { Progress } from './models'
import { uid, useResource, type Resource } from './ui'

export type GoalProgress = {
  view_version: 'goal-progress-v1'; organization_id: string; job_id: string
  state: string; revision: number; generation: number
  target_contacts: number | null; time_budget_minutes: number | null
  contacts_found: number; articles_examined: number; yield_percent: number | null
  elapsed_seconds: number | null; eta_seconds: number | null
  stop_reason: 'quota_exhausted' | 'target_reached' | 'time_budget_reached' | null
  contacts_basis: 'accepted_and_review_needed_associations' | 'new_accepted_and_review_needed_associations'; elapsed_includes_pauses: true
}

const whole = (value: string, low: number, high: number) => {
  const text = value.trim()
  if (!text) return undefined
  const number = Number(text)
  if (!/^[0-9]+$/.test(text) || number < low || number > high) throw new Error(`Enter a whole number from ${low} to ${high}, or leave it blank.`)
  return number
}
// Optional goal fields for the job request: omitted when blank (the server refuses null).
export function goalOptions(targetContacts: string, budgetMinutes: string, newOnly = false): { target_contacts?: number; time_budget_minutes?: number; count_new_contacts_only?: true } {
  const target = whole(targetContacts, 1, 10000), budget = whole(budgetMinutes, 1, 1440)
  // Only new contacts count towards a target; without a target the choice means nothing.
  return { ...(target === undefined ? {} : { target_contacts: target }), ...(budget === undefined ? {} : { time_budget_minutes: budget }), ...(newOnly && target !== undefined ? { count_new_contacts_only: true as const } : {}) }
}
export function duration(seconds: number | null) {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return 'Unknown'
  const total = Math.round(seconds), hours = Math.floor(total / 3600), minutes = Math.floor((total % 3600) / 60), rest = total % 60
  return hours ? `${hours} h ${minutes} min` : minutes ? `${minutes} min ${rest} s` : `${rest} s`
}
const reasons: Record<string, string> = { target_reached: 'Target number of contacts reached', time_budget_reached: 'Time budget used up', quota_exhausted: 'Monthly resolution quota used up' }

export function GoalPanel({ resource, organization, job, progress }: { resource: Resource<GoalProgress>; organization: string; job: string; progress: Resource<Progress> }) {
  const value = resource.data, current = progress.data
  const unavailable = resource.loading || resource.stale || resource.error || !value || !current || value.view_version !== 'goal-progress-v1' ||
    value.organization_id !== organization || value.job_id !== job || current.job_id !== job || value.revision !== current.revision || value.generation !== current.generation
  if (unavailable) return <section aria-label="Goal progress"><h4>Goal progress</h4><p role="status">Goal progress is unavailable. Refresh before relying on earlier values.</p></section>
  return <section aria-label="Goal progress"><h4>Goal progress</h4>
    <p>{value.target_contacts === null && value.time_budget_minutes === null ? 'No goal set: the job runs until its article limit or the end of the results.' : `Goal: ${value.target_contacts === null ? '' : `${value.target_contacts} contacts`}${value.target_contacts !== null && value.time_budget_minutes !== null ? ' or ' : ''}${value.time_budget_minutes === null ? '' : `${value.time_budget_minutes} minutes`}, whichever comes first.`}</p>
    {value.stop_reason && <p className="notice">Stopped: {reasons[value.stop_reason]}.</p>}
    <div className="stats">
      <div><strong>{value.contacts_found}</strong><span>{value.contacts_basis === 'new_accepted_and_review_needed_associations' ? 'New contacts found' : 'Contacts found'}{value.target_contacts === null ? '' : ` of ${value.target_contacts}`}</span></div>
      <div><strong>{value.articles_examined}</strong><span>Articles examined</span></div>
      <div><strong>{value.yield_percent === null ? 'Unknown' : `${value.yield_percent}%`}</strong><span>Yield (contacts per article)</span></div>
      <div><strong>{duration(value.elapsed_seconds)}</strong><span>Elapsed, pauses included</span></div>
      <div><strong>{value.eta_seconds === null ? '—' : duration(value.eta_seconds)}</strong><span>Estimated time left</span></div>
    </div>
    <p>Contacts are accepted and review-waiting associations. The estimate assumes the current pace continues; it is not a promise.</p>
  </section>
}
export function CurrentJobGoal({ scope, job, progress, revision }: { scope: ApiScope; job: string; progress: Resource<Progress>; revision: number }) {
  const resource = useResource<GoalProgress>(scope, progress.data ? '/jobs/' + uid(job) + '/goal' : null, revision)
  return <GoalPanel resource={scope.closed ? { loading: false } : resource} organization={scope.organization} job={job} progress={progress} />
}
