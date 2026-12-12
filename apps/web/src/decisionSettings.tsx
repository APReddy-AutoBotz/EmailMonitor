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
  for (const [bucket] of buckets) {
    const raw = (form.thresholds[bucket] ?? '').trim()
    if (!raw) continue
    const value = Number(raw)
    if (!/^(0(\.\d{1,3})?|1(\.0{1,3})?)$/.test(raw) || value < 0.5 || value > 1) throw new Error(`The threshold for ${bucket.replaceAll('_', ' ')} must be between 0.5 and 1.`)
    thresholds[bucket] = value
  }
  if (form.provider === 'jev') {
    if (!settings.external_available) throw new Error('No external decision provider is switched on for this deployment.')
    if (!settings.notice_acknowledged_at && !form.acknowledge) throw new Error('Acknowledge the data notice before choosing the external provider.')
  }
  return { expected_revision: settings.revision, provider: form.provider, acknowledge_notice: form.acknowledge, thresholds }
}

function Editor({ c, settings }: { c: Context; settings: DecisionSettings }) {
  const [form, setForm] = useState<DecisionForm>(() => decisionForm(settings)), [problem, setProblem] = useState('')
  const set = (change: Partial<DecisionForm>) => setForm({ ...form, ...change })
  return <form aria-label="Decision settings" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = decisionChange(form, settings); void c.act('Save decision settings', () => c.scope.write('/decision-settings', body), 'Decision settings saved.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    {problem && <p role="alert" className="error">{problem}</p>}
    <fieldset><legend>Who sorts replies</legend>
      <label className="check"><input type="radio" name="provider" checked={form.provider === 'rules'} onChange={() => set({ provider: 'rules' })} />Rules only: bounces and automatic replies are sorted; every other reply goes to a person</label>
      <label className="check"><input type="radio" name="provider" disabled={!settings.external_available} checked={form.provider === 'jev'} onChange={() => set({ provider: 'jev' })} />External provider (Jev){settings.external_available ? '' : ': not available in this deployment'}</label>
    </fieldset>
    {!settings.notice_acknowledged_at && settings.external_available && <label className="check"><input type="checkbox" checked={form.acknowledge} onChange={event => set({ acknowledge: event.target.checked })} />I have read the data notice above and accept it for this organization</label>}
    <fieldset><legend>Confidence needed per bucket (blank: {DEFAULT_THRESHOLD})</legend><div className="formgrid">
      {buckets.map(([bucket, label]) => <label key={bucket}>{label}<input inputMode="decimal" placeholder={String(DEFAULT_THRESHOLD)} value={form.thresholds[bucket] ?? ''} onChange={event => set({ thresholds: { ...form.thresholds, [bucket]: event.target.value } })} /></label>)}
    </div><p>Below its bucket's threshold a reply goes to a person. Automatic acknowledgements stay off for any bucket whose measured precision is under 0.97 (document 104).</p></fieldset>
    <button type="submit">Save decision settings</button>
  </form>
}

export function DecisionSettingsPanel({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false)
  const settings = useResource<DecisionSettings>(c.scope, open ? '/decision-settings' : null, c.revision)
  const manager = c.can('decision.manage')
  return <section className="decision-settings" aria-labelledby="decision-settings-title"><h4 id="decision-settings-title">Reply decisions</h4>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide decision settings' : 'Show decision settings'}</button>
    {open && <Load resource={settings}>{data => <>
      <dl>
        <div><dt>Sorted by</dt><dd>{data.provider === 'jev' ? 'External provider (Jev)' : 'Rules only'}</dd></div>
        <div><dt>Data notice</dt><dd>{data.notice_acknowledged_at ? <>Acknowledged <Time value={data.notice_acknowledged_at} zone={c.zone} /></> : 'Not acknowledged'}</dd></div>
        <div><dt>External decisions this month</dt><dd>{data.usage_this_month.decisions} ({data.usage_this_month.input_tokens} input tokens, cost {data.usage_this_month.cost.toFixed(4)})</dd></div>
      </dl>
      <blockquote className="notice" aria-label="Data notice">{data.notice}</blockquote>
      {manager ? <Editor key={data.revision} c={c} settings={data} /> : <p>Owners and admins change these settings.</p>}
    </>}</Load>}
  </section>
}
