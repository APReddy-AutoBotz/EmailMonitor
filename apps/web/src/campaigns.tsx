import { useState } from 'react'
import type { Mailbox } from './mailboxes'
import type { Contact, Page } from './models'
import type { MessageTemplate } from './templates'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-4.3: campaigns. Until go-live, messages go only to the owner's seed addresses.
export type Campaign = {
  id: string; name: string; template_id: string; template_version: number; mailbox_id: string
  state: 'draft' | 'approved' | 'paused' | 'completed' | 'cancelled'; daily_cap: number; min_gap_seconds: number
  window_start: number; window_end: number; time_zone: string; created_at: string; approved_at: string | null
  row_version: number; warm_up: boolean; counts: Record<string, number>
}
export type SendResult = { outcome: string; message_id?: string | null }
const outcomes: Record<string, string> = {
  sent: 'Sent.', nothing_pending: 'Nothing left to send.', skipped_suppressed: 'Skipped: the address is suppressed.',
  skipped_not_seed: 'Skipped: not a seed address (sending is test-only until go-live).', failed: 'The provider refused the message.',
  outside_sending_window: 'Outside the sending window.', daily_cap_reached: "The mailbox reached today's cap.", minimum_gap: 'Too soon after the last message.',
  mailbox_not_ready: 'The mailbox has not passed its check.', sending_profile_missing: 'Enter the sender details (Settings) before sending.', warm_up_cap_reached: "The mailbox is warming up and reached today's smaller allowance.", recipient_taken: 'Another send took that recipient; try again.',
}
const address = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export function approveCampaign(c: Context, row: Campaign) {
  c.confirm('Approve campaign', `Approve "${row.name}" with template version ${row.template_version} for ${Object.values(row.counts).reduce((a, b) => a + b, 0)} contacts. The template, mailbox and contacts can no longer change.`, () => c.scope.write(`/campaigns/${uid(row.id)}/approve`, { expected_revision: row.row_version }))
}
export function changeCampaign(c: Context, row: Campaign, action: 'pause' | 'resume' | 'cancel') {
  return c.act(`${action[0].toUpperCase()}${action.slice(1)} campaign`, () => c.scope.write(`/campaigns/${uid(row.id)}/${action}`, { expected_revision: row.row_version }))
}
export async function sendNext(c: Context, row: Campaign) {
  const result = await c.scope.write<SendResult>(`/campaigns/${uid(row.id)}/send-next`, undefined)
  c.refresh()
  return outcomes[result.outcome] ?? result.outcome
}
export function seedInput(value: string) {
  const typed = value.trim().toLowerCase()
  if (!address.test(typed)) throw new Error('Enter one of your own test addresses exactly.')
  return typed
}

export type CampaignForm = { name: string; template_id: string; mailbox_id: string; daily_cap: string; min_gap_seconds: string; window_start: string; window_end: string; time_zone: string; warm_up: boolean }
export const emptyCampaignForm: CampaignForm = { name: '', template_id: '', mailbox_id: '', daily_cap: '100', min_gap_seconds: '45', window_start: '9', window_end: '17', time_zone: 'UTC', warm_up: false }
function whole(value: string, low: number, high: number, label: string) {
  const n = Number(value.trim())
  if (!/^\d+$/.test(value.trim()) || n < low || n > high) throw new Error(`${label} must be a whole number from ${low} to ${high}.`)
  return n
}
/** The request body for a new campaign. Contacts are chosen from accepted results only, by id; no address is typed. */
export function campaignInput(form: CampaignForm, chosen: Contact[]) {
  const name = form.name.trim()
  if (!name || name.length > 100) throw new Error('Give the campaign a name of up to 100 characters.')
  if (!form.template_id || !form.mailbox_id) throw new Error('Choose a template and a mailbox.')
  if (!chosen.length) throw new Error('Choose at least one accepted contact.')
  if (chosen.length > 500) throw new Error('Choose at most 500 contacts.')
  if (chosen.some(contact => contact.state !== 'accepted')) throw new Error('Only accepted contacts can be chosen.')
  const start = whole(form.window_start, 0, 23, 'Window start'), end = whole(form.window_end, 1, 24, 'Window end')
  if (end <= start) throw new Error('The sending window must end after it starts.')
  return {
    name, template_id: form.template_id, mailbox_id: form.mailbox_id,
    recipients: chosen.map(contact => ({ batch_id: contact.batch_id, association_id: contact.association_id })),
    daily_cap: whole(form.daily_cap, 1, 1000, 'Daily cap'), min_gap_seconds: whole(form.min_gap_seconds, 10, 86400, 'Minimum gap'),
    window_start: start, window_end: end, time_zone: form.time_zone.trim() || 'UTC', warm_up: form.warm_up,
  }
}
export function contactsPath(job: string) {
  return '/contacts?' + new URLSearchParams({ state: 'accepted', author_target: 'all', query: '', limit: '100', job_id: job.trim() }).toString()
}
const jobId = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

function NewCampaign({ c, done }: { c: Context; done: (message: string) => void }) {
  const [form, setForm] = useState<CampaignForm>(emptyCampaignForm), [job, setJob] = useState(''), [picked, setPicked] = useState<Record<string, Contact>>({}), [problem, setProblem] = useState('')
  const templates = useResource<MessageTemplate[]>(c.scope, '/templates', c.revision)
  const mailboxes = useResource<Mailbox[]>(c.scope, '/mailboxes', c.revision)
  const contacts = useResource<Page<Contact>>(c.scope, jobId.test(job.trim()) ? contactsPath(job) : null, c.revision)
  const set = (change: Partial<CampaignForm>) => setForm({ ...form, ...change })
  const key = (contact: Contact) => contact.batch_id + ':' + contact.association_id
  const toggle = (contact: Contact, on: boolean) => { const next = { ...picked }; if (on) next[key(contact)] = contact; else delete next[key(contact)]; setPicked(next) }
  return <form aria-label="New campaign" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = campaignInput(form, Object.values(picked)); void c.act('Create campaign', () => c.scope.write('/campaigns', body), 'Campaign created as a draft. An owner or admin approves it before anything is sent.').then(() => { setForm(emptyCampaignForm); setPicked({}); done('Campaign created as a draft.') }) } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    <h5>New campaign</h5>
    {problem && <p role="alert" className="error">{problem}</p>}
    <div className="formgrid">
      <label>Name<input value={form.name} maxLength={100} onChange={event => set({ name: event.target.value })} /></label>
      <Load resource={templates}>{list => <label>Template<select value={form.template_id} onChange={event => set({ template_id: event.target.value })}><option value="">Choose a template</option>{list.filter(t => t.state === 'active').map(t => <option key={t.id} value={t.id}>{t.name} (version {t.current_version})</option>)}</select></label>}</Load>
      <Load resource={mailboxes}>{list => <label>Mailbox<select value={form.mailbox_id} onChange={event => set({ mailbox_id: event.target.value })}><option value="">Choose a checked mailbox</option>{list.filter(m => m.state === 'ready').map(m => <option key={m.id} value={m.id}>{m.address}</option>)}</select></label>}</Load>
      <label>Daily cap<input type="number" min={1} max={1000} value={form.daily_cap} onChange={event => set({ daily_cap: event.target.value })} /></label>
      <label>Minimum gap in seconds<input type="number" min={10} max={86400} value={form.min_gap_seconds} onChange={event => set({ min_gap_seconds: event.target.value })} /></label>
      <label>Window starts at hour<input type="number" min={0} max={23} value={form.window_start} onChange={event => set({ window_start: event.target.value })} /></label>
      <label>Window ends at hour<input type="number" min={1} max={24} value={form.window_end} onChange={event => set({ window_end: event.target.value })} /></label>
      <label>Time zone<input value={form.time_zone} maxLength={64} onChange={event => set({ time_zone: event.target.value })} /></label>
    </div>
    <label className="check"><input type="checkbox" checked={form.warm_up} onChange={event => set({ warm_up: event.target.checked })} />Warm up a new mailbox (20 messages on its first sending day, doubling each day up to the cap)</label>
    <fieldset><legend>Contacts</legend><p>Choose accepted contacts from one extraction job. Addresses come only from results; none can be typed here.</p>
      <label>Job ID<input value={job} placeholder="e.g. 00000000-..." onChange={event => setJob(event.target.value)} /></label>
      {jobId.test(job.trim()) && <Load resource={contacts}>{page => page.items.length ? <table><caption>Accepted contacts of this job ({Object.keys(picked).length} chosen)</caption><thead><tr><th>Choose</th><th>Name</th><th>Email</th></tr></thead><tbody>{page.items.map(contact => <tr key={key(contact)}><td><input type="checkbox" aria-label={`Choose ${contact.normalized_address ?? contact.raw_address}`} checked={key(contact) in picked} onChange={event => toggle(contact, event.target.checked)} /></td><td>{contact.author_name ?? ''}</td><td>{contact.normalized_address ?? contact.raw_address}</td></tr>)}</tbody></table> : <Empty>No accepted contacts in this job.</Empty>}</Load>}
    </fieldset>
    <button type="submit">Create draft campaign</button>
  </form>
}

function Seeds({ c }: { c: Context }) {
  const seeds = useResource<string[]>(c.scope, '/seed-addresses', c.revision)
  const [value, setValue] = useState(''), [problem, setProblem] = useState('')
  const owner = c.can('seed_address.manage')
  return <section aria-label="Seed addresses"><h5>Seed addresses</h5><p>Until you switch on go-live, campaigns send only to these addresses of your own.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    <Load resource={seeds}>{list => list.length ? <ul>{list.map(item => <li key={item}>{item}{owner && <button type="button" onClick={() => void c.act('Remove seed address', () => c.scope.write('/seed-addresses/remove', { address: item }))}>Remove</button>}</li>)}</ul> : <Empty>No seed addresses yet.</Empty>}</Load>
    {owner && <label>Add a seed address<input value={value} maxLength={320} onChange={event => setValue(event.target.value)} /><button type="button" onClick={() => { setProblem(''); try { const typed = seedInput(value); void c.act('Add seed address', () => c.scope.write('/seed-addresses', { address: typed })) } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>Add</button></label>}
  </section>
}

export function Campaigns({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false), [notice, setNotice] = useState('')
  const rows = useResource<Campaign[]>(c.scope, open ? '/campaigns' : null, c.revision)
  const runner = c.can('campaign.run'), approver = c.can('campaign.approve')
  return <section className="campaigns" aria-labelledby="campaigns-title"><h4 id="campaigns-title">Campaigns</h4>
    <p>A campaign sends one template version from one mailbox to chosen accepted contacts, only after an owner or admin approves it. Each message is paced by the mailbox's daily cap, the minimum gap and the sending window, and suppression is checked again just before it goes.</p>
    {notice && <p role="status">{notice}</p>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide campaigns' : 'Show campaigns'}</button>
    {open && <>{runner && <Seeds c={c} />}{runner && <NewCampaign c={c} done={setNotice} />}<Load resource={rows}>{data => data.length ? <table><caption>Campaigns for this organization</caption><thead><tr><th>Name</th><th>State</th><th>Contacts</th><th>Pacing</th><th>Action</th></tr></thead><tbody>{data.map(row => <tr key={row.id + row.row_version}>
      <td>{row.name} <small>template version {row.template_version}</small></td>
      <td>{row.state}{row.approved_at && <> since <Time value={row.approved_at} zone={c.zone} /></>}</td>
      <td>{Object.entries(row.counts).map(([state, n]) => `${n} ${state.replaceAll('_', ' ')}`).join(', ')}</td>
      <td>{row.daily_cap} a day{row.warm_up ? ' (warming up)' : ''}, {row.min_gap_seconds} s apart, {row.window_start}:00 to {row.window_end}:00 {row.time_zone}</td>
      <td>
        {approver && row.state === 'draft' && <button type="button" onClick={() => approveCampaign(c, row)}>Approve</button>}
        {runner && row.state === 'approved' && <><button type="button" onClick={() => void sendNext(c, row).then(setNotice, (error: unknown) => setNotice(error instanceof Error ? error.message : String(error)))}>Send next</button><button type="button" onClick={() => void changeCampaign(c, row, 'pause')}>Pause</button></>}
        {runner && row.state === 'paused' && <button type="button" onClick={() => void changeCampaign(c, row, 'resume')}>Resume</button>}
        {runner && ['draft', 'approved', 'paused'].includes(row.state) && <button type="button" className="danger" onClick={() => c.confirm('Cancel campaign', `Cancel "${row.name}". Nothing more will be sent from it.`, () => c.scope.write(`/campaigns/${uid(row.id)}/cancel`, { expected_revision: row.row_version }))}>Cancel</button>}
      </td>
    </tr>)}</tbody></table> : <Empty>No campaigns yet.</Empty>}</Load></>}
  </section>
}
