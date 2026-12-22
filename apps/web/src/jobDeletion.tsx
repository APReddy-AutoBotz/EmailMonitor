import { useMemo, useState } from 'react'
import { ApiError, errorMessage } from './client'
import type { Job } from './models'
import { Time, uid, type Context, type Resource } from './ui'

type Reason = 'privacy_request' | 'owner_request'
export type DeletionReceipt = { organization_id: string; id: string; job_id: string; reason: Reason | 'retention_expired'; stage: 'fenced' | 'purged'; created_at: string; purged_at: string | null; backup_replay_required: true }
const reasons = { privacy_request: 'Someone asked us to delete their data', owner_request: 'We no longer want this search', retention_expired: 'Kept as long as allowed' } as const
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
export function deletionJob(context: Context, resource: Resource<Job>, id: string): Job | undefined {
  const job = resource.data
  return context.scope.closed || !context.can('organization.lifecycle') || !uuid.test(id) || resource.loading || resource.stale || resource.error || !job || job.id !== id || job.kind !== 'extraction' ? undefined : job
}
export function deletionReceipt(value: unknown, organization: string, job: string): DeletionReceipt | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
  const row = value as DeletionReceipt
  if (row.organization_id !== organization || row.job_id !== job || typeof row.id !== 'string' || !uuid.test(row.id) || !['privacy_request', 'owner_request', 'retention_expired'].includes(row.reason) || !['fenced', 'purged'].includes(row.stage) || row.backup_replay_required !== true || typeof row.created_at !== 'string' || !Number.isFinite(Date.parse(row.created_at)) || (row.stage === 'fenced' ? row.purged_at !== null : typeof row.purged_at !== 'string' || !Number.isFinite(Date.parse(row.purged_at)))) return undefined
  return row
}
export function confirmJobDeletion(context: Context, resource: Resource<Job>, id: string, reason: string, attempted: () => void, received: (receipt: DeletionReceipt) => void) {
  const job = deletionJob(context, resource, id)
  if (!job) throw new ApiError(409, 'Only an owner can delete a search. Load the search again first.')
  if (!['privacy_request', 'owner_request'].includes(reason)) throw new ApiError(422, 'Choose a reason.')
  const captured = { ...job }, organization = context.scope.organization, selectedReason = reason as Reason
  let submitted = false
  context.confirm('Delete search for good', `Delete search ${id}. Reason: ${reasons[selectedReason].toLowerCase()}. This cannot be undone. The search and its contacts are blocked at once. All files made so far in this organization stop working, also files from other searches. The data is erased from the server and from backups later, in separate steps that this page does not do.`, async () => {
    if (submitted) throw new ApiError(409, 'The request was already sent. Check what happened before you try again.')
    if (context.scope.closed || !context.can('organization.lifecycle')) throw new ApiError(403, 'Only an owner can delete a search.')
    const current = await context.scope.request<Job>('/jobs/' + uid(id))
    if (context.scope.closed || context.scope.organization !== organization || !context.can('organization.lifecycle') || !current || current.id !== id || current.kind !== captured.kind || current.row_version !== captured.row_version || current.generation !== captured.generation || current.state !== captured.state) throw new ApiError(409, 'The search changed. Load it again, then confirm again.')
    if (submitted) throw new ApiError(409, 'The request was already sent.')
    submitted = true; attempted()
    const value = await context.scope.write<unknown>('/privacy/deletions', { job_id: id, reason: selectedReason })
    const receipt = deletionReceipt(value, organization, id)
    if (context.scope.closed || !receipt) throw new ApiError(0, 'We could not confirm the deletion. Check the search before you try again.')
    received(receipt)
  })
}
export function JobDeletion({ context, resource, id }: { context: Context; resource: Resource<Job>; id: string }) {
  const owner = useMemo(() => ({}), [context.scope, id])
  const [selection, setSelection] = useState<{ owner: object; reason: string }>(), [failure, setFailure] = useState<{ owner: object; error: string }>(), [submission, setSubmission] = useState<{ owner: object; receipt?: DeletionReceipt }>()
  const reason = selection?.owner === owner ? selection.reason : '', error = failure?.owner === owner ? failure.error : undefined, attempted = submission?.owner === owner, receipt = attempted ? submission.receipt : undefined
  if (!context.can('organization.lifecycle') || context.scope.closed) return null
  const current = deletionJob(context, resource, id)
  return <section aria-label="Delete search"><h4>Delete this search</h4>
    <p>Only an owner can do this. The search and its contacts are blocked at once, and all files made so far in this organization stop working. The data is erased from the server and from backups later, in separate steps.</p>
    {receipt ? <div role="status"><p>Deletion recorded. Receipt: {receipt.id}. Search {receipt.job_id} is {receipt.stage === 'purged' ? 'erased' : 'blocked'}. Reason: {reasons[receipt.reason].toLowerCase()}.</p><p>Recorded <Time value={receipt.created_at} zone={context.zone} />. Nothing is erased from the server or its backups yet.</p></div> : attempted ? <p role="status">The request was sent, but we do not know yet whether it worked. Do not send it again. Load the search again, or ask the person who runs this server.</p> : <>
      {!current && <p role="status">We cannot delete this search until it is fully loaded.</p>}
      <label>Reason for deleting<select value={reason} onChange={event => { setSelection({ owner, reason: event.target.value }); setFailure(undefined) }}><option value="">Choose a reason</option><option value="privacy_request">{reasons.privacy_request}</option><option value="owner_request">{reasons.owner_request}</option></select></label>
      <button disabled={!current || !reason} onClick={() => { try { confirmJobDeletion(context, resource, id, reason, () => setSubmission({ owner }), receipt => setSubmission({ owner, receipt })) } catch (failure) { setFailure({ owner, error: errorMessage(failure) }) } }}>Delete this search</button>
    </>}{error && <p role="alert">{error}</p>}
  </section>
}
