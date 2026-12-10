import { useState } from 'react'
import type { Mailbox } from './mailboxes'
import { Empty, Load, Time, useResource, type Context } from './ui'

// WP-6.2: the manager digest settings (owner and admin). Off by default; until go-live
// a digest goes only to the owner's seed addresses, and a period is never sent twice.
export type DigestSettings = { enabled: boolean; frequency: 'daily' | 'hourly'; hour_utc: number; mailbox_id: string | null; recipients: string[]; revision: number }
export type DigestPreview = { start: string; end: string; subject: string; body: string }
export type DigestSend = { recipient: string; outcome: 'sent' | 'already_sent' | 'skipped_not_seed' }
export type DigestForm = { enabled: boolean; frequency: 'daily' | 'hourly'; hour_utc: string; mailbox_id: string; recipients: string }
const address = /^[^@\s]+@[^@\s]+\.[^@\s]+$/
const outcomes: Record<DigestSend['outcome'], string> = { sent: 'sent', already_sent: 'already sent for this period', skipped_not_seed: 'skipped: not a seed address (test-only until go-live)' }

export function digestForm(settings: DigestSettings): DigestForm {
  return { enabled: settings.enabled, frequency: settings.frequency, hour_utc: String(settings.hour_utc), mailbox_id: settings.mailbox_id ?? '', recipients: settings.recipients.join('\n') }
}
/** The change request: recipients exactly as typed, one per line, at most 20. */
export function digestChange(form: DigestForm, revision: number) {
  const recipients = [...new Set(form.recipients.split(/[\n,]/).map(value => value.trim().toLowerCase()).filter(Boolean))]
  if (recipients.length > 20) throw new Error('At most 20 recipients.')
  const wrong = recipients.find(value => !address.test(value) || value.length > 320)
  if (wrong) throw new Error(`Enter each recipient address exactly: ${wrong}`)
  const hour = Number(form.hour_utc.trim())
  if (!/^\d+$/.test(form.hour_utc.trim()) || hour > 23) throw new Error('The hour must be a whole number from 0 to 23.')
  if (form.enabled && (!form.mailbox_id || !recipients.length)) throw new Error('Choose a mailbox and at least one recipient to switch the digest on.')
  return { expected_revision: revision, enabled: form.enabled, frequency: form.frequency, hour_utc: hour, mailbox_id: form.mailbox_id || null, recipients }
}
export function sendSummary(results: DigestSend[]) {
  return results.length ? results.map(item => `${item.recipient}: ${outcomes[item.outcome]}`).join('; ') : 'No recipients.'
}

function Editor({ c, settings }: { c: Context; settings: DigestSettings }) {
  const [form, setForm] = useState<DigestForm>(() => digestForm(settings)), [problem, setProblem] = useState('')
  const mailboxes = useResource<Mailbox[]>(c.scope, '/mailboxes', c.revision)
  const set = (change: Partial<DigestForm>) => setForm({ ...form, ...change })
  return <form aria-label="Digest settings" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = digestChange(form, settings.revision); void c.act('Save digest settings', () => c.scope.write('/digest-settings', body), body.enabled ? 'Digest switched on.' : 'Digest settings saved.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    {problem && <p role="alert" className="error">{problem}</p>}
    <label className="check"><input type="checkbox" checked={form.enabled} onChange={event => set({ enabled: event.target.checked })} />Send the digest automatically</label>
    <div className="formgrid">
      <label>How often<select value={form.frequency} onChange={event => set({ frequency: event.target.value as DigestForm['frequency'] })}><option value="daily">Daily</option><option value="hourly">Hourly</option></select></label>
      <label>Daily at hour (UTC)<input type="number" min={0} max={23} disabled={form.frequency === 'hourly'} value={form.hour_utc} onChange={event => set({ hour_utc: event.target.value })} /></label>
      <Load resource={mailboxes}>{list => <label>Send from<select value={form.mailbox_id} onChange={event => set({ mailbox_id: event.target.value })}><option value="">Choose a checked mailbox</option>{list.filter(m => m.state === 'ready' || m.id === form.mailbox_id).map(m => <option key={m.id} value={m.id}>{m.address}</option>)}</select></label>}</Load>
      <label>Recipients (one per line, up to 20)<textarea rows={3} value={form.recipients} onChange={event => set({ recipients: event.target.value })} /></label>
    </div>
    <button type="submit">Save digest settings</button>
  </form>
}

export function DigestPanel({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false), [showPreview, setShowPreview] = useState(false), [notice, setNotice] = useState('')
  const manager = c.can('digest.manage')
  const settings = useResource<DigestSettings>(c.scope, open && manager ? '/digest-settings' : null, c.revision)
  const preview = useResource<DigestPreview>(c.scope, open && manager && showPreview ? '/digest/preview' : null, c.revision)
  if (!manager) return null
  return <section className="digest" aria-labelledby="digest-title"><h4 id="digest-title">Manager digest</h4>
    <p>A short email with the reply numbers for the last completed period and the oldest replies waiting for a person. It is off until you switch it on, and until go-live it goes only to your seed addresses.</p>
    {notice && <p role="status">{notice}</p>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide digest settings' : 'Show digest settings'}</button>
    {open && <Load resource={settings}>{data => <>
      <Editor key={data.revision} c={c} settings={data} />
      <button type="button" aria-expanded={showPreview} onClick={() => setShowPreview(!showPreview)}>{showPreview ? 'Hide preview' : 'Preview the next digest'}</button>
      {showPreview && <Load resource={preview}>{p => <figure><figcaption>{p.subject} (<Time value={p.start} zone={c.zone} /> to <Time value={p.end} zone={c.zone} />)</figcaption><pre>{p.body}</pre></figure>}</Load>}
      {data.enabled ? <button type="button" onClick={() => c.confirm('Send the digest now', `Send the digest for the last completed period to ${data.recipients.length} recipient(s). A period already sent is not sent again.`, async () => { setNotice(sendSummary(await c.scope.write<DigestSend[]>('/digest/send-now', undefined))) })}>Send now</button> : <Empty>Switch the digest on to send it.</Empty>}
    </>}</Load>}
  </section>
}
