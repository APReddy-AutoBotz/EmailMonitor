import { useState } from 'react'
import { ApiError, errorMessage } from './client'
import type { Contact } from './models'
import { uid, type Context, type Resource } from './ui'

type Reason = 'privacy_request' | 'source_restriction'
const reasons = { privacy_request: 'The person asked for it', source_restriction: 'The source does not allow it' } as const
export function suppressionContact(context: Context, resource: Resource<Contact>, selected: Contact): Contact | undefined {
  const row = resource.data
  return context.scope.closed || !context.can('source.policy.manage') || resource.loading || resource.error || resource.stale || !row || row.organization_id !== context.scope.organization || row.batch_id !== selected.batch_id || row.association_id !== selected.association_id ? undefined : row
}
export function confirmContactSuppression(context: Context, resource: Resource<Contact>, selected: Contact, reason: string, closeEvidence: () => void) {
  const row = suppressionContact(context, resource, selected)
  if (!row) throw new ApiError(409, 'Load this contact again first.')
  if (!['privacy_request', 'source_restriction'].includes(reason)) throw new ApiError(422, 'Choose a reason.')
  const captured = { ...row }, selectedReason = reason as Reason
  closeEvidence()
  context.confirm('Do not contact this person', `Block ${captured.raw_address} throughout this organization, in every search. Reason: ${reasons[selectedReason].toLowerCase()}. Contacts and files with this address may no longer be available. You cannot undo this here.`, async () => {
    if (context.scope.closed || !context.can('source.policy.manage')) throw new ApiError(403, 'Your role cannot do this.')
    const current = await context.scope.request<Contact>('/contacts/' + uid(captured.association_id) + '?batch_id=' + uid(captured.batch_id))
    if (context.scope.closed || !context.can('source.policy.manage') || !current || current.organization_id !== context.scope.organization || current.batch_id !== captured.batch_id || current.association_id !== captured.association_id || current.revision !== captured.revision || current.raw_address !== captured.raw_address) throw new ApiError(409, 'The contact changed. Load it again, then confirm again.')
    // Send the retained value unchanged; only the existing server privacy grammar normalizes it.
    const receipt = await context.scope.write<{ organization_id: string; id: string; kind: string; active: boolean }>('/privacy/suppressions', { kind: 'contact', value: captured.raw_address, reason: selectedReason })
    if (context.scope.closed || !receipt || receipt.organization_id !== context.scope.organization || receipt.kind !== 'contact' || receipt.active !== true || typeof receipt.id !== 'string') throw new ApiError(0, 'We could not confirm the block. Load the contact again before you try again.')
  })
}
export function ContactSuppression({ context, resource, selected, closeEvidence }: { context: Context; resource: Resource<Contact>; selected: Contact; closeEvidence: () => void }) {
  const [reason, setReason] = useState(''), [error, setError] = useState<string>()
  const current = suppressionContact(context, resource, selected)
  return <section aria-label="Do not contact"><h4>Do not contact</h4>
    {!context.can('source.policy.manage') ? <p>Your role cannot block an address. Ask an owner or admin.</p> : <>
      <p>Use this when the person asked not to be contacted, or when the source does not allow it. The address is blocked in every search. Blocked records do not come back, even if the block is lifted later.</p>
      {!current && <p role="status">The contact must be loaded first.</p>}
      <label>Reason for blocking<select value={reason} onChange={event => { setReason(event.target.value); setError(undefined) }}><option value="">Choose a reason</option><option value="privacy_request">{reasons.privacy_request}</option><option value="source_restriction">{reasons.source_restriction}</option></select></label>
      <button type="button" disabled={!current || !reason} onClick={() => { try { confirmContactSuppression(context, resource, selected, reason, closeEvidence) } catch (failure) { setError(errorMessage(failure)) } }}>Block this address</button>
      {error && <p role="alert">{error}</p>}
    </>}
  </section>
}
