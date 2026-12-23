import { useState } from 'react'
import type { Mailbox } from './mailboxes'
import type { Contact, Job, Page } from './models'
import type { MessageTemplate } from './templates'
import { personLabel, usePeople, type Person } from './people'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'
import { searchTopic } from './views'

// WP-4.3: campaigns. Until go-live, messages go only to the owner's seed addresses.
export type Campaign = {
  id: string; name: string; template_id: string; template_version: number; mailbox_id: string
  state: 'draft' | 'approved' | 'paused' | 'completed' | 'cancelled'; daily_cap: number; min_gap_seconds: number
  window_start: number; window_end: number; time_zone: string; created_at: string; approved_at: string | null
  row_version: number; warm_up: boolean; counts: Record<string, number>
}
/** `recent_contact` is set while a person waits and would be skipped if we sent now (document 116). */
export type RecentContact = { sent_at: string; campaign: string; journal: string }
export type Recipient = { association_id: string; batch_id: string; address: string; state: string; sent_at: string | null; sent_by?: string | null; recent_contact?: RecentContact | null }
export type SendResult = { outcome: string; message_id?: string | null }
const outcomes: Record<string, string> = {
  sent: 'Sent.', nothing_pending: 'Nothing left to send.', skipped_suppressed: 'Skipped: this person asked not to be contacted, or the address is blocked.',
  skipped_recent: 'Skipped: your company emailed this person recently. Settings shows how many days to wait.',
  skipped_not_seed: 'Skipped: not one of your test addresses. Until you go live, only those get email.', failed: 'The mail provider refused the message.',
  outside_sending_window: 'Not sent: it is outside the sending hours.', daily_cap_reached: "Not sent: the mailbox reached its most for today.", minimum_gap: 'Not sent yet: it is too soon after the last message.',
  mailbox_not_ready: 'Not sent: the mailbox has not passed its check. See Settings.', sending_profile_missing: 'Not sent: enter the sender details in Settings first.', warm_up_cap_reached: "Not sent: the new mailbox reached its smaller number for today.", recipient_taken: 'Someone else just sent that one. Try again.', skipped_unavailable: 'Skipped: this contact is no longer available.',
}
const address = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export function approveCampaign(c: Context, row: Campaign) {
  c.confirm('Approve campaign', `Approve "${row.name}" with message version ${row.template_version} for ${Object.values(row.counts).reduce((a, b) => a + b, 0)} contacts. After this, the message, mailbox and contacts cannot change.`, () => c.scope.write(`/campaigns/${uid(row.id)}/approve`, { expected_revision: row.row_version }))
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
/** The request body for a new campaign. Contacts are chosen from confirmed results only, by id; no address is typed. */
export function campaignInput(form: CampaignForm, chosen: Contact[]) {
  const name = form.name.trim()
  if (!name || name.length > 100) throw new Error('Give the campaign a name of up to 100 characters.')
  if (!form.template_id || !form.mailbox_id) throw new Error('Choose a message and a mailbox.')
  if (!chosen.length) throw new Error('Choose at least one contact.')
  if (chosen.length > 500) throw new Error('Choose at most 500 contacts.')
  if (chosen.some(contact => contact.state !== 'accepted')) throw new Error('Only confirmed contacts can be chosen.')
  const start = whole(form.window_start, 0, 23, 'Send from hour'), end = whole(form.window_end, 1, 24, 'Send until hour')
  if (end <= start) throw new Error('The sending hours must end after they start.')
  return {
    name, template_id: form.template_id, mailbox_id: form.mailbox_id,
    recipients: chosen.map(contact => ({ batch_id: contact.batch_id, association_id: contact.association_id })),
    daily_cap: whole(form.daily_cap, 1, 1000, 'Most messages a day'), min_gap_seconds: whole(form.min_gap_seconds, 10, 86400, 'Seconds between messages'),
    window_start: start, window_end: end, time_zone: form.time_zone.trim() || 'UTC', warm_up: form.warm_up,
  }
}
export function contactsPath(job: string) {
  return '/contacts?' + new URLSearchParams({ state: 'accepted', author_target: 'all', query: '', limit: '100', job_id: job.trim() }).toString()
}
const contactKey = (contact: Contact) => contact.batch_id + ':' + contact.association_id


const states: Record<Campaign['state'], string> = { draft: 'Waiting for approval', approved: 'Approved', paused: 'Paused', completed: 'Finished', cancelled: 'Stopped' }
const recipientStates: Record<string, string> = { pending: 'waiting', sent: 'sent', skipped_suppressed: 'skipped (do not contact)', skipped_not_seed: 'skipped (not a test address)', skipped_recent: 'skipped (your company emailed this person recently)', failed: 'failed' }
export function recipientCounts(counts: Record<string, number>) {
  return Object.entries(counts).map(([state, n]) => `${n} ${recipientStates[state] ?? state.replaceAll('_', ' ')}`).join(', ')
}

export function RecipientTable({ rows, zone, people, me }: { rows: Recipient[]; zone: string; people?: Person[]; me?: string }) {
  return <div className="tablewrap" tabIndex={0}><table><caption>People in this campaign</caption><thead><tr><th>Email address</th><th>Status</th><th>Good to know</th></tr></thead><tbody>{rows.map(row => <tr key={row.batch_id + ':' + row.association_id}>
    <td>{row.address}</td><td>{recipientStates[row.state] ?? row.state.replaceAll('_', ' ')}</td>
    <td>{row.sent_at ? <>Sent <Time value={row.sent_at} zone={zone} />{row.sent_by && <> by {personLabel(people, row.sent_by, me)}</>}</> : row.recent_contact ? <>Would be skipped now: {row.recent_contact.journal} emailed this person on <Time value={row.recent_contact.sent_at} zone={zone} /> (campaign “{row.recent_contact.campaign}”)</> : '—'}</td>
  </tr>)}</tbody></table></div>
}
function Recipients({ c, campaign, close }: { c: Context; campaign: Campaign; close: () => void }) {
  const rows = useResource<Recipient[]>(c.scope, `/campaigns/${uid(campaign.id)}/recipients`, c.revision)
  const people = usePeople(c)
  return <section aria-label={`People in ${campaign.name}`}><h5>People in “{campaign.name}”</h5>
    <button type="button" onClick={close}>Close people</button>
    <Load resource={rows}>{data => data.length ? <RecipientTable rows={data} zone={c.zone} people={people.data} me={c.identity} /> : <Empty>No people in this campaign.</Empty>}</Load>
  </section>
}
const clock = (hour: number) => `${String(hour).padStart(2, '0')}:00`

/** Confirmed contacts of one search, a page at a time. Choices stay when the page changes. */
function ContactChoice({ c, picked, choose }: { c: Context; picked: Record<string, Contact>; choose: (contacts: Contact[], on: boolean) => void }) {
  const [job, setJob] = useState(''), [cursors, setCursors] = useState<string[]>([])
  const jobs = useResource<Job[]>(c.scope, '/jobs', c.revision)
  const cursor = cursors[cursors.length - 1]
  const contacts = useResource<Page<Contact>>(c.scope, job ? contactsPath(job) + (cursor ? '&' + new URLSearchParams({ cursor }) : '') : null, c.revision)
  const total = Object.keys(picked).length
  return <fieldset><legend>Who gets it</legend><p>Choose a search, then its confirmed contacts. You cannot type an address here.</p>
    <Load resource={jobs}>{list => { const searches = list.filter(row => row.kind === 'extraction' && row.state !== 'draft'); return searches.length ? <label>Search<select value={job} onChange={event => { setJob(event.target.value); setCursors([]) }}><option value="">Choose a search</option>{searches.map(row => <option key={row.id} value={row.id}>{searchTopic(row)} ({new Date(row.created_at).toLocaleDateString(undefined, { timeZone: 'UTC' })})</option>)}</select></label> : <Empty>No searches yet. Find authors first.</Empty> }}</Load>
    <p role="status">{total} of at most 500 contacts chosen.</p>
    {job && <Load resource={contacts}>{page => page.items.length ? <>
      <div className="actions"><button type="button" onClick={() => choose(page.items, true)}>Choose all {page.items.length} below</button><button type="button" onClick={() => choose(page.items, false)}>Clear these</button></div>
      <div className="tablewrap" tabIndex={0}><table><caption>Confirmed contacts of this search</caption><thead><tr><th>Choose</th><th>Name</th><th>Email address</th></tr></thead><tbody>{page.items.map(contact => <tr key={contactKey(contact)}><td><input type="checkbox" aria-label={`Choose ${contact.normalized_address ?? contact.raw_address}`} checked={contactKey(contact) in picked} onChange={event => choose([contact], event.target.checked)} /></td><td>{contact.author_name ?? 'No name'}</td><td>{contact.normalized_address ?? contact.raw_address}</td></tr>)}</tbody></table></div>
      {(cursors.length > 0 || page.next_cursor) && <div className="actions"><button type="button" disabled={!cursors.length} onClick={() => setCursors(cursors.slice(0, -1))}>Previous contacts</button><button type="button" disabled={!page.next_cursor} onClick={() => { if (page.next_cursor) setCursors([...cursors, page.next_cursor]) }}>Next contacts</button></div>}
    </> : <Empty>This search has no confirmed contacts. Check its contacts first.</Empty>}</Load>}
  </fieldset>
}

function NewCampaign({ c, done }: { c: Context; done: (message: string) => void }) {
  const [form, setForm] = useState<CampaignForm>(emptyCampaignForm), [picked, setPicked] = useState<Record<string, Contact>>({}), [problem, setProblem] = useState('')
  const templates = useResource<MessageTemplate[]>(c.scope, '/templates', c.revision)
  const mailboxes = useResource<Mailbox[]>(c.scope, '/mailboxes', c.revision)
  const set = (change: Partial<CampaignForm>) => setForm({ ...form, ...change })
  const choose = (contacts: Contact[], on: boolean) => { const next = { ...picked }; for (const contact of contacts) if (on) next[contactKey(contact)] = contact; else delete next[contactKey(contact)]; setPicked(next) }
  return <form aria-label="New campaign" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = campaignInput(form, Object.values(picked)); void c.act('Create campaign', async () => { await c.scope.write('/campaigns', body); setForm(emptyCampaignForm); setPicked({}); done('Campaign saved. An owner or admin must approve it before anything is sent.') }, 'Campaign saved. An owner or admin must approve it before anything is sent.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    <h5>New campaign</h5>
    <div className="formgrid">
      <label>Name (only your team sees it)<input value={form.name} maxLength={100} onChange={event => set({ name: event.target.value })} /></label>
      <Load resource={templates}>{list => <label>Message<select value={form.template_id} onChange={event => set({ template_id: event.target.value })}><option value="">Choose a message</option>{list.filter(t => t.state === 'active').map(t => <option key={t.id} value={t.id}>{t.name} (version {t.current_version})</option>)}</select></label>}</Load>
      <Load resource={mailboxes}>{list => <label>Send from<select value={form.mailbox_id} onChange={event => set({ mailbox_id: event.target.value })}><option value="">Choose a mailbox that passed its check</option>{list.filter(m => m.state === 'ready').map(m => <option key={m.id} value={m.id}>{m.address}</option>)}</select></label>}</Load>
    </div>
    <ContactChoice c={c} picked={picked} choose={choose} />
    <details><summary>Sending speed and hours (optional)</summary><p>Slow, steady sending keeps your mailbox from being treated as spam.</p><div className="formgrid">
      <label>Most messages a day<input type="number" min={1} max={1000} value={form.daily_cap} onChange={event => set({ daily_cap: event.target.value })} /></label>
      <label>Seconds between messages<input type="number" min={10} max={86400} value={form.min_gap_seconds} onChange={event => set({ min_gap_seconds: event.target.value })} /></label>
      <label>Send from hour (0 to 23)<input type="number" min={0} max={23} value={form.window_start} onChange={event => set({ window_start: event.target.value })} /></label>
      <label>Send until hour (1 to 24)<input type="number" min={1} max={24} value={form.window_end} onChange={event => set({ window_end: event.target.value })} /></label>
      <label>Time zone<input value={form.time_zone} maxLength={64} onChange={event => set({ time_zone: event.target.value })} /></label>
    </div>
    <label className="check"><input type="checkbox" checked={form.warm_up} onChange={event => set({ warm_up: event.target.checked })} />This is a new mailbox: start with 20 messages on the first day and double each day, up to the most a day</label></details>
    {problem && <p role="alert" className="error">{problem}</p>}
    <button type="submit">Save campaign for approval</button>
  </form>
}

function Seeds({ c }: { c: Context }) {
  const seeds = useResource<string[]>(c.scope, '/seed-addresses', c.revision)
  const [value, setValue] = useState(''), [problem, setProblem] = useState('')
  const owner = c.can('seed_address.manage')
  return <details><summary>Your test addresses</summary><p>Until your organization goes live, campaigns send only to these addresses of your own. Every other contact is skipped.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    <Load resource={seeds}>{list => list.length ? <ul>{list.map(item => <li key={item}>{item} {owner && <button type="button" onClick={() => void c.act('Remove test address', () => c.scope.write('/seed-addresses/remove', { address: item }))}>Remove<span className="visually-hidden"> {item}</span></button>}</li>)}</ul> : <Empty>No test addresses yet.</Empty>}</Load>
    {owner ? <div className="actions"><label>Add a test address<input value={value} maxLength={320} onChange={event => setValue(event.target.value)} /></label><button type="button" onClick={() => { setProblem(''); try { const typed = seedInput(value); void c.act('Add test address', () => c.scope.write('/seed-addresses', { address: typed })) } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>Add</button></div> : <p>Only an owner can change this list.</p>}
  </details>
}

export function Campaigns({ context: c }: { context: Context }) {
  const [writing, setWriting] = useState(false), [shown, setShown] = useState<string>(), [notice, setNotice] = useState('')
  const rows = useResource<Campaign[]>(c.scope, '/campaigns', c.revision)
  const runner = c.can('campaign.run'), approver = c.can('campaign.approve')
  return <section className="campaigns" aria-labelledby="campaigns-title"><h4 id="campaigns-title">2. Send it to contacts</h4>
    <p>A campaign sends one message to the contacts you choose. An owner or admin must approve it first. Just before each message goes, we check again that the person did not ask to be left alone, and that nobody in your company emailed them recently.</p>
    {notice && <p role="status" className="notice">{notice}</p>}
    {runner && <button type="button" className={writing ? undefined : 'primary'} aria-expanded={writing} onClick={() => setWriting(!writing)}>{writing ? 'Close new campaign' : 'New campaign'}</button>}
    {runner && writing && <NewCampaign c={c} done={message => { setNotice(message); setWriting(false) }} />}
    <Load resource={rows}>{data => data.length ? <><div className="tablewrap" tabIndex={0}><table><caption>Your campaigns</caption><thead><tr><th>Name</th><th>Status</th><th>Messages</th><th>Speed</th><th>Action</th></tr></thead><tbody>{data.map(row => <tr key={row.id + row.row_version}>
      <td>{row.name}<br /><small>Message version {row.template_version}</small></td>
      <td>{states[row.state] ?? row.state}{row.approved_at && <><br /><small>Approved <Time value={row.approved_at} zone={c.zone} /></small></>}</td>
      <td>{recipientCounts(row.counts)}</td>
      <td>At most {row.daily_cap} a day{row.warm_up ? ' (starting slowly)' : ''}, {row.min_gap_seconds} seconds apart, from {clock(row.window_start)} to {clock(row.window_end)} ({row.time_zone})</td>
      <td><div className="actions">
        <button type="button" aria-expanded={shown === row.id} onClick={() => setShown(shown === row.id ? undefined : row.id)}>{shown === row.id ? 'Hide people' : 'See people'}<span className="visually-hidden"> in {row.name}</span></button>
        {approver && row.state === 'draft' && <button type="button" className="primary" onClick={() => approveCampaign(c, row)}>Approve</button>}
        {runner && row.state === 'approved' && <><button type="button" onClick={() => void sendNext(c, row).then(setNotice, (error: unknown) => setNotice(error instanceof Error ? error.message : String(error)))}>Send one message</button><button type="button" onClick={() => void changeCampaign(c, row, 'pause')}>Pause</button></>}
        {runner && row.state === 'paused' && <button type="button" onClick={() => void changeCampaign(c, row, 'resume')}>Resume</button>}
        {runner && ['draft', 'approved', 'paused'].includes(row.state) && <button type="button" className="danger" onClick={() => c.confirm('Stop campaign', `Stop "${row.name}" for good. Nothing more will be sent from it.`, () => c.scope.write(`/campaigns/${uid(row.id)}/cancel`, { expected_revision: row.row_version }))}>Stop</button>}
      </div></td>
    </tr>)}</tbody></table></div>{data.filter(row => row.id === shown).map(row => <Recipients key={row.id} c={c} campaign={row} close={() => setShown(undefined)} />)}<p>“Send one message” sends the next message only. This version does not send the rest by itself.</p></> : <Empty>No campaigns yet.</Empty>}</Load>
    {runner && <Seeds c={c} />}
  </section>
}
