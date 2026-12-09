import { useState } from 'react'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-4.3: campaigns. Until go-live, messages go only to the owner's seed addresses.
export type Campaign = {
  id: string; name: string; template_id: string; template_version: number; mailbox_id: string
  state: 'draft' | 'approved' | 'paused' | 'completed' | 'cancelled'; daily_cap: number; min_gap_seconds: number
  window_start: number; window_end: number; time_zone: string; created_at: string; approved_at: string | null
  row_version: number; counts: Record<string, number>
}
export type SendResult = { outcome: string; message_id?: string | null }
const outcomes: Record<string, string> = {
  sent: 'Sent.', nothing_pending: 'Nothing left to send.', skipped_suppressed: 'Skipped: the address is suppressed.',
  skipped_not_seed: 'Skipped: not a seed address (sending is test-only until go-live).', failed: 'The provider refused the message.',
  outside_sending_window: 'Outside the sending window.', daily_cap_reached: "The mailbox reached today's cap.", minimum_gap: 'Too soon after the last message.',
  mailbox_not_ready: 'The mailbox has not passed its check.', recipient_taken: 'Another send took that recipient; try again.',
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
    {open && <>{runner && <Seeds c={c} />}<Load resource={rows}>{data => data.length ? <table><caption>Campaigns for this organization</caption><thead><tr><th>Name</th><th>State</th><th>Contacts</th><th>Pacing</th><th>Action</th></tr></thead><tbody>{data.map(row => <tr key={row.id + row.row_version}>
      <td>{row.name} <small>template version {row.template_version}</small></td>
      <td>{row.state}{row.approved_at && <> since <Time value={row.approved_at} zone={c.zone} /></>}</td>
      <td>{Object.entries(row.counts).map(([state, n]) => `${n} ${state.replaceAll('_', ' ')}`).join(', ')}</td>
      <td>{row.daily_cap} a day, {row.min_gap_seconds} s apart, {row.window_start}:00 to {row.window_end}:00 {row.time_zone}</td>
      <td>
        {approver && row.state === 'draft' && <button type="button" onClick={() => approveCampaign(c, row)}>Approve</button>}
        {runner && row.state === 'approved' && <><button type="button" onClick={() => void sendNext(c, row).then(setNotice, (error: unknown) => setNotice(error instanceof Error ? error.message : String(error)))}>Send next</button><button type="button" onClick={() => void changeCampaign(c, row, 'pause')}>Pause</button></>}
        {runner && row.state === 'paused' && <button type="button" onClick={() => void changeCampaign(c, row, 'resume')}>Resume</button>}
        {runner && ['draft', 'approved', 'paused'].includes(row.state) && <button type="button" className="danger" onClick={() => c.confirm('Cancel campaign', `Cancel "${row.name}". Nothing more will be sent from it.`, () => c.scope.write(`/campaigns/${uid(row.id)}/cancel`, { expected_revision: row.row_version }))}>Cancel</button>}
      </td>
    </tr>)}</tbody></table> : <Empty>No campaigns yet.</Empty>}</Load></>}
  </section>
}
