import { useState } from 'react'
import { Load, Time, useResource, type Context } from './ui'

// WP-5.2: how replies are sorted into buckets (migration 0044, document 18). Every member
// reads the settings; owners and admins change them. The external provider (Jev) can be
// chosen only when the deployment has one and after the data notice is acknowledged,
// and the notice text is the server's, shown as sent.
export type DecisionSettings = {
  provider: 'rules' | 'jev'; revision: number; thresholds: Record<string, number>; notice: string
  notice_acknowledged_at: string | null; external_available: boolean
  usage_this_month: { decisions: number; input_tokens: number; cost: number }
}
export type DecisionForm = { provider: 'rules' | 'jev'; acknowledge: boolean; thresholds: Record<string, string> }
export const DEFAULT_THRESHOLD = 0.9
// The buckets of monitor/decisions.py BUCKETS that a provider can decide (not needs_person).
export const buckets: [string, string][] = [
  ['submission', 'Sends or offers a manuscript'],
  ['interested', 'Interested and wants details'],
  ['reviewer_accepts', 'Accepts a review invitation'],
  ['reviewer_declines', 'Declines a review invitation'],
  ['question', 'Asks a question'],
  ['unsubscribe', 'Not interested, or asks to stop'],
  ['out_of_office', 'Out of office or other automatic reply'],
  ['bounce', 'Delivery failure report'],
  ['complaint', 'Complains about the email or sender'],
  ['spam', 'Spam or irrelevant'],
]

export function decisionForm(settings: DecisionSettings): DecisionForm {
  return { provider: settings.provider, acknowledge: false, thresholds: Object.fromEntries(Object.entries(settings.thresholds).map(([k, v]) => [k, String(v)])) }
}
/** The change request. A blank threshold means the default; any other must be 0.5 to 1. */
export function decisionChange(form: DecisionForm, settings: DecisionSettings) {
  const thresholds: Record<string, number> = {}
  for (const [bucket, label] of buckets) {
    const raw = (form.thresholds[bucket] ?? '').trim()
    if (!raw) continue
    const value = Number(raw)
    if (!/^(0(\.\d{1,3})?|1(\.0{1,3})?)$/.test(raw) || value < 0.5 || value > 1) throw new Error(`How sure we must be for “${label}” must be between 0.5 and 1.`)
    thresholds[bucket] = value
  }
  if (form.provider === 'jev') {
    if (!settings.external_available) throw new Error('Jev is not set up in this installation.')
    if (!settings.notice_acknowledged_at && !form.acknowledge) throw new Error('Accept the data notice before choosing Jev.')
  }
  return { expected_revision: settings.revision, provider: form.provider, acknowledge_notice: form.acknowledge, thresholds }
}

function Editor({ c, settings }: { c: Context; settings: DecisionSettings }) {
  const [form, setForm] = useState<DecisionForm>(() => decisionForm(settings)), [problem, setProblem] = useState('')
  const set = (change: Partial<DecisionForm>) => setForm({ ...form, ...change })
  return <form aria-label="Reply sorting settings" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = decisionChange(form, settings); void c.act('Save sorting settings', () => c.scope.write('/decision-settings', body), 'Sorting settings saved.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    {problem && <p role="alert" className="error">{problem}</p>}
    <fieldset><legend>Who sorts replies</legend>
      <label className="check"><input type="radio" name="provider" checked={form.provider === 'rules'} onChange={() => set({ provider: 'rules' })} />Simple rules: we sort out undelivered mail and automatic replies. A person reads every other reply.</label>
      <label className="check"><input type="radio" name="provider" disabled={!settings.external_available} checked={form.provider === 'jev'} onChange={() => set({ provider: 'jev' })} />Jev, an outside AI service: it reads each reply and says what it is about{settings.external_available ? '' : ' (not set up here)'}</label>
    </fieldset>
    {!settings.notice_acknowledged_at && settings.external_available && <label className="check"><input type="checkbox" checked={form.acknowledge} onChange={event => set({ acknowledge: event.target.checked })} />I have read the data notice above and accept it for this organization</label>}
    <fieldset><legend>How sure Jev must be, from 0.5 to 1 (empty means {DEFAULT_THRESHOLD})</legend><div className="formgrid">
      {buckets.map(([bucket, label]) => <label key={bucket}>{label}<input inputMode="decimal" placeholder={String(DEFAULT_THRESHOLD)} value={form.thresholds[bucket] ?? ''} onChange={event => set({ thresholds: { ...form.thresholds, [bucket]: event.target.value } })} /></label>)}
    </div><p>When Jev is less sure than this, a person reads the reply. The app does not answer anyone by itself.</p></fieldset>
    <button type="submit">Save</button>
  </form>
}

export function DecisionSettingsPanel({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false)
  const settings = useResource<DecisionSettings>(c.scope, open ? '/decision-settings' : null, c.revision)
  const manager = c.can('decision.manage')
  return <section className="decision-settings" aria-labelledby="decision-settings-title"><h4 id="decision-settings-title">How replies are sorted</h4>
    <p>Choose who decides what each reply is about.</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close sorting settings' : 'Show sorting settings'}</button>
    {open && <Load resource={settings}>{data => <>
      <dl>
        <div><dt>Sorted by</dt><dd>{data.provider === 'jev' ? 'Jev (outside AI service)' : 'Simple rules'}</dd></div>
        <div><dt>Data notice</dt><dd>{data.notice_acknowledged_at ? <>Accepted <Time value={data.notice_acknowledged_at} zone={c.zone} /></> : 'Not accepted yet'}</dd></div>
        <div><dt>Replies Jev sorted this month</dt><dd>{data.usage_this_month.decisions} ({data.usage_this_month.input_tokens} words or word parts read, cost {data.usage_this_month.cost.toFixed(4)})</dd></div>
      </dl>
      <blockquote className="notice" aria-label="Data notice">{data.notice}</blockquote>
      {manager ? <Editor key={data.revision} c={c} settings={data} /> : <p>Only owners and admins can change this.</p>}
    </>}</Load>}
  </section>
}
