import type { ApiScope } from './client'
import type { Contact } from './models'
import { Time, uid, useResource, type Resource } from './ui'

export type ReviewRecord = { id: string; association_id: string; actor: string; action: 'accept' | 'reject' | 'correct' | 'unlink'; expected_revision: number; reason: string; created_at: string }
function isReviewRecord(value: unknown): value is ReviewRecord {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false
  const row = value as Record<string, unknown>
  return ['id', 'association_id', 'actor', 'reason', 'created_at'].every(key => typeof row[key] === 'string') && typeof row.expected_revision === 'number' && Number.isSafeInteger(row.expected_revision) && row.expected_revision >= 0 && typeof row.action === 'string' && ['accept', 'reject', 'correct', 'unlink'].includes(row.action)
}
export function currentHistoryContact(resource: Resource<Contact>, organization: string, batch: string, association: string): boolean {
  return !resource.loading && !resource.error && !resource.stale && resource.data?.organization_id === organization && resource.data.batch_id === batch && resource.data.association_id === association
}
export function ReviewHistoryPanel({ resource, current, association, zone }: { resource: Resource<ReviewRecord[]>; current: boolean; association: string; zone: string }) {
  const unavailable = !current || resource.loading || resource.error || resource.stale || !Array.isArray(resource.data) || resource.data.length > 100 || !resource.data.every(isReviewRecord)
  const rows = unavailable ? [] : resource.data!.filter(row => row.association_id === association)
  return <section aria-label="Earlier decisions"><h4>Earlier decisions</h4>
    {unavailable ? <p role="status">{current && resource.loading ? 'Loading earlier decisions…' : 'We could not load the earlier decisions. Reload this contact.'}</p> : <>
      <p>Decisions about this contact. We look at the first 100 decisions for this article.</p>
      {resource.data!.length === 100 && <p role="status">This article has 100 decisions or more, so later ones may be missing here.</p>}
      {rows.length === 0 ? <p>No decisions found for this contact. That does not prove that nobody checked it.</p> : <details><summary>See the decisions ({rows.length})</summary><ol>{rows.map(row => <li key={row.id}>
        <p>Decision: {row.action} · made on version {row.expected_revision}</p>
        <p>Person (ID): {row.actor} · <Time value={row.created_at} zone={zone} /></p><blockquote>{row.reason}</blockquote>
      </li>)}</ol></details>}
      <p>An earlier decision may no longer apply. It never changes what the article says.</p>
    </>}
  </section>
}
export function CurrentReviewHistory({ scope, batch, association, contact, zone }: { scope: ApiScope; batch: string; association: string; contact: Resource<Contact>; zone: string }) {
  const current = !scope.closed && currentHistoryContact(contact, scope.organization, batch, association)
  const resource = useResource<ReviewRecord[]>(scope, current ? '/association-batches/' + uid(batch) + '/reviews' : null)
  return <ReviewHistoryPanel resource={resource} current={current} association={association} zone={zone} />
}
