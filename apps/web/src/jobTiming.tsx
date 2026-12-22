import type { ApiScope } from './client'
import type { Progress } from './models'
import { Time, uid, useResource, type Resource } from './ui'

export type JobTiming = {
  view_version: 'job-timing-v1'; organization_id: string; job_id: string
  revision: number; generation: number; state: string
  basis: 'first_queued_to_current_terminal_event'
  availability: 'recorded' | 'not_started' | 'not_terminal' | 'not_recorded' | 'inconsistent'
  queued_at: string | null; terminal_at: string | null; elapsed_seconds: number | null
  includes_waiting_and_pauses: true
}
export function JobTimingPanel({ resource, organization, job, progress, zone }: {
  resource: Resource<JobTiming>; organization: string; job: string; progress: Resource<Progress>; zone: string
}) {
  const value = resource.data, current = progress.data
  const unavailable = resource.loading || resource.stale || resource.error || !value || progress.loading || progress.stale || progress.error || !current ||
    value.organization_id !== organization || value.job_id !== job || current.organization_id !== organization || current.job_id !== job ||
    value.revision !== current.revision || value.generation !== current.generation || value.state !== current.state ||
    value.view_version !== 'job-timing-v1' || value.basis !== 'first_queued_to_current_terminal_event' || value.includes_waiting_and_pauses !== true
  const recorded = !unavailable && value.availability === 'recorded' && value.queued_at && value.terminal_at && value.elapsed_seconds !== null && Number.isFinite(value.elapsed_seconds) && value.elapsed_seconds >= 0
  return <section aria-label="How long it took"><h4>How long it took</h4>
    {unavailable ? <p role="status">{resource.loading || progress.loading ? 'Loading the time…' : 'We could not load the time. Refresh to try again.'}</p> : recorded ? <dl>
      <div><dt>Started</dt><dd><Time value={value.queued_at!} zone={zone} /></dd></div>
      <div><dt>Ended</dt><dd><Time value={value.terminal_at!} zone={zone} /></dd></div>
      <div><dt>Seconds from start to end</dt><dd>{value.elapsed_seconds!.toFixed(3)}</dd></div>
    </dl> : <p>{value.availability === 'not_terminal' ? 'Not finished yet.' : value.availability === 'not_started' ? 'Not started yet.' : 'The start or end was not recorded, so we do not know.'}</p>}
    <p>Waiting and pauses are included. This is not what you are billed for and no promise for other searches. Trying failed articles again is timed separately.</p>
  </section>
}
export function CurrentJobTiming({ scope, job, progress, revision, zone }: {
  scope: ApiScope; job: string; progress: Resource<Progress>; revision: number; zone: string
}) {
  const resource = useResource<JobTiming>(scope, progress.data ? '/jobs/' + uid(job) + '/timing' : null, revision)
  return <JobTimingPanel resource={scope.closed ? { loading: false } : resource} organization={scope.organization} job={job} progress={progress} zone={zone} />
}
