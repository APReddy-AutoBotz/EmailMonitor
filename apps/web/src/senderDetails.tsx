import { useState } from 'react'
import { Load, Time, useResource, type Context } from './ui'

// Decision D6: the organisation's legal name and postal address, printed above the
// opt-out line of every campaign message. A campaign is approved only once they exist.
// Whether the tenant is live (may write beyond its seed addresses) is read only here:
// the deployment operator switches it on with `provision go-live` on the owner's say-so.
export type SendingProfile = { legal_name: string | null; postal_address: string | null; revision: number; live: boolean; live_at: string | null }
export type SenderForm = { legal_name: string; postal_address: string }
const control = /[\u0000-\u001f\u007f]/
const addressControl = /[\u0000-\u0009\u000b-\u001f\u007f]/

/** The change request, cleaned as the server cleans it, with the revision. */
export function senderChange(form: SenderForm, revision: number) {
  const legal_name = form.legal_name.trim()
  const postal_address = form.postal_address.replace(/\r\n/g, '\n').split('\n').map(line => line.trim()).join('\n').replace(/\n{2,}/g, '\n').trim()
  if (legal_name.length < 2 || legal_name.length > 200 || control.test(legal_name)) throw new Error('Enter the legal name on one line (2 to 200 characters).')
  if (postal_address.length < 10 || postal_address.length > 500 || addressControl.test(postal_address)) throw new Error('Enter the full postal address (10 to 500 characters).')
  return { expected_revision: revision, legal_name, postal_address }
}

export function liveStatus(profile: SendingProfile, zone: string) {
  return profile.live ? <>Live since <Time value={profile.live_at ?? ''} zone={zone} />: campaign and summary emails can go to any address that passes the other checks.</> : <>Not live yet: emails go only to your own test addresses. The person who runs this server switches it on when an owner asks.</>
}

function Editor({ c, profile }: { c: Context; profile: SendingProfile }) {
  const [form, setForm] = useState<SenderForm>({ legal_name: profile.legal_name ?? '', postal_address: profile.postal_address ?? '' }), [problem, setProblem] = useState('')
  return <form aria-label="Sender details" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = senderChange(form, profile.revision); void c.act('Save sender details', () => c.scope.write('/sending-profile', body), 'Sender details saved.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    {problem && <p role="alert" className="error">{problem}</p>}
    <div className="formgrid">
      <label>Legal name of your company<input value={form.legal_name} maxLength={200} onChange={event => setForm({ ...form, legal_name: event.target.value })} /></label>
      <label>Postal address<textarea rows={3} value={form.postal_address} maxLength={500} onChange={event => setForm({ ...form, postal_address: event.target.value })} /></label>
    </div>
    <button type="submit">Save sender details</button>
  </form>
}

export function SenderDetails({ context: c }: { context: Context }) {
  const profile = useResource<SendingProfile>(c.scope, '/sending-profile', c.revision)
  const editor = c.can('mailbox.manage')
  return <section className="sender-details" aria-labelledby="sender-title"><h4 id="sender-title">Who the emails come from</h4>
    <p>These details and a way to unsubscribe are at the end of every campaign email. Without them no campaign can be approved.</p>
    <Load resource={profile}>{data => <>
      <p role="status">{liveStatus(data, c.zone)}</p>
      {editor ? <Editor key={data.revision} c={c} profile={data} /> : data.legal_name ? <address>{data.legal_name}<br />{(data.postal_address ?? '').split('\n').map((line, i) => <span key={i}>{line}<br /></span>)}</address> : <p>No sender details yet. An owner or admin enters them.</p>}
    </>}</Load>
  </section>
}
