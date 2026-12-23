import { personLabel, usePeople, type Person } from './people'
import { useState } from 'react'
import { ApiError } from './client'
import { buckets } from './decisionSettings'
import { InboxList, MessageText, type InboxFilter } from './inbox'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-5.4 and WP-6.1: the attention queue and the reply dashboard. The queue loads at once; the numbers load when opened.
export type Numbers = {
  journal_id: string | null; journal_name: string | null; mailbox_id: string | null; address: string | null
  sent: number; bounced: number; replies: number; matched_replies: number; reply_rate: number | null
  buckets: Record<string, number>; auto_acknowledged: number; answered_by_person: number; waiting: number
  oldest_waiting_seconds: number | null; median_first_response_seconds: number | null
}
export type PersonNumbers = { identity_id: string | null; name: string | null; sent: number; bounced: number; replies: number; reply_rate: number | null; buckets: Record<string, number> }
export type Board = { start: string; end: string; granularity: 'day' | 'hour'; time_zone?: string; mailboxes: Numbers[]; totals: Numbers; trend: { start: string; sent: number; replies: number }[]; people_shown: 'everyone' | 'own'; people: PersonNumbers[] }
export type Item = {
  id: string; inbound_message_id: string; mailbox_id: string; journal_id: string; subject: string; from_address: string | null
  received_at: string; bucket: string | null; suggested_bucket: string | null; status: 'open' | 'replied' | 'closed'
  assignee_id: string | null; opened_at: string; first_response_at: string | null; revision: number; age_seconds: number
}

const bucketNames: Record<string, string> = { ...Object.fromEntries(buckets), needs_person: 'Not sure', undecided: 'Not sorted yet' }
export function bucketName(bucket: string | null) { return bucket === null ? 'Not sorted yet' : bucketNames[bucket] ?? bucket.replaceAll('_', ' ') }

export function duration(seconds: number | null): string {
  if (seconds === null) return '—'
  if (seconds < 3600) return `${Math.max(0, Math.round(seconds / 60))} min`
  if (seconds < 172800) return `${Math.round(seconds / 3600)} h`
  return `${Math.round(seconds / 86400)} days`
}
export function periodQuery(days: number, now: Date, granularity: 'day' | 'hour', zone = 'UTC'): string {
  const end = new Date(Math.ceil(now.getTime() / 3600000) * 3600000)
  const start = new Date(end.getTime() - days * 86400000)
  return `?start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}&granularity=${granularity}${zone === 'UTC' ? '' : `&zone=${encodeURIComponent(zone)}`}`
}
/** The inbox list behind one dashboard number. Replies are replies and new messages, as the dashboard counts them. */
export function drill(board: Board, row: Numbers, what: 'replies' | 'bounced', label: string): InboxFilter {
  return { mailbox_id: row.mailbox_id, kinds: what === 'replies' ? ['reply', 'other'] : ['bounce'], start: board.start, end: board.end, label: `${what === 'replies' ? 'replies' : 'not delivered'} · ${label}` }
}
export function rate(value: number | null) { return value === null ? '—' : `${(value * 100).toFixed(1)}%` }

export function changeItem(c: Context, item: Item, status: Item['status'], assignee: string | null) {
  const label = status === item.status ? 'Take this reply' : status === 'replied' ? 'Mark as answered' : status === 'closed' ? 'Mark as no answer needed' : 'Put back in the list'
  return c.act(label, () => c.scope.write(`/attention/${uid(item.id)}`, { expected_revision: item.revision, status, assignee_id: assignee }))
}

async function downloadBoard(c: Context, query: string) {
  const response = await c.scope.response('/reply-dashboard.xlsx' + query)
  if (response.headers.get('content-type') !== 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') throw new ApiError(0, 'Unexpected file format.')
  const object = URL.createObjectURL(await response.blob())
  try { const link = document.createElement('a'); link.href = object; link.download = 'reply-dashboard.xlsx'; link.click() }
  finally { setTimeout(() => URL.revokeObjectURL(object), 1000) }
}

function Row({ row, label, open }: { row: Numbers; label: string; open?: (what: 'replies' | 'bounced') => void }) {
  const said = Object.entries(row.buckets).sort((a, b) => b[1] - a[1])
  return <tr><th scope="row">{label}</th><td>{row.sent}</td><td>{open && row.bounced > 0 ? <button type="button" className="link" aria-label={`Show ${row.bounced} not delivered for ${label}`} onClick={() => open('bounced')}>{row.bounced}</button> : row.bounced}</td><td>{open && row.replies > 0 ? <button type="button" className="link" aria-label={`Show ${row.replies} replies for ${label}`} onClick={() => open('replies')}>{row.replies}</button> : row.replies}</td><td>{rate(row.reply_rate)}</td><td>{said.length ? <ul className="said">{said.map(([name, n]) => <li key={name}>{bucketName(name)}: {n}</li>)}</ul> : '—'}</td><td>{row.auto_acknowledged}</td><td>{row.answered_by_person}</td><td>{row.waiting}{row.waiting > 0 && <> (oldest {duration(row.oldest_waiting_seconds)})</>}</td><td>{duration(row.median_first_response_seconds)}</td></tr>
}

/** Document 121: one row for each person who sent emails or got replies in the period. Every kind without its own column is in "Other replies". */
export function PersonFigures({ c, board }: { c: Context; board: Pick<Board, 'people' | 'people_shown'> }) {
  const all = board.people_shown === 'everyone'
  return <section aria-labelledby="person-figures-title"><h5 id="person-figures-title">{all ? 'By person' : 'Your own numbers'}</h5>
    <p>{all ? 'Who sent the emails and what came back.' : 'Your emails and what came back. Owners, admins and managers see everyone.'} A reply counts for the person who sent the email, not for the person who answered it.</p>
    {board.people.length ? <div className="tablewrap" tabIndex={0}><table><caption>{all ? 'Most emails first' : 'Your emails'}</caption>
      <thead><tr><th>Person</th><th>Sent</th><th>Not delivered</th><th>Replies</th><th>Reply rate</th><th>Manuscripts</th><th>Questions</th><th>Interested</th><th>Other replies</th></tr></thead>
      <tbody>{board.people.map(row => {
        const kind = (name: string) => row.buckets[name] ?? 0
        const id = row.identity_id, mine = id !== null && id === c.identity
        return <tr key={id ?? 'unknown'}><th scope="row">{id === null ? 'Sender not recorded' : mine ? row.name ? `${row.name} (you)` : 'You' : row.name ?? 'Someone without a name'}{id !== null && !mine && row.name === null && <><br /><small>{id}</small></>}</th>
          <td>{row.sent}</td><td>{row.bounced}</td><td>{row.replies}</td><td>{rate(row.reply_rate)}</td><td>{kind('submission')}</td><td>{kind('question')}</td><td>{kind('interested')}</td><td>{row.replies - kind('submission') - kind('question') - kind('interested')}</td></tr>
      })}</tbody></table></div> : <Empty>{all ? 'Nobody sent an email or got a reply in this period.' : 'You sent no emails and got no replies in this period.'}</Empty>}
    <p>Compare with care. Replies to earlier emails count in this period, so a rate can be above 100%. Journals and author lists differ too.{board.people.some(row => row.identity_id === null) && ' "Sender not recorded" holds emails sent before the app kept track of who sent them.'}</p>
  </section>
}

export function ReplyDashboard({ context: c, now = () => new Date() }: { context: Context; now?: () => Date }) {
  const [open, setOpen] = useState(false), [days, setDays] = useState(7), [granularity, setGranularity] = useState<'day' | 'hour'>('day')
  const [query, setQuery] = useState(() => periodQuery(7, now(), 'day', c.zone)), [messages, setMessages] = useState<InboxFilter>()
  const board = useResource<Board>(c.scope, open ? '/reply-dashboard' + query : null, c.revision)
  const choose = (d: number, g: 'day' | 'hour') => { setDays(d); setGranularity(g); setQuery(periodQuery(d, now(), g, c.zone)); setMessages(undefined) }
  return <section className="reply-dashboard" aria-labelledby="reply-dashboard-title"><h4 id="reply-dashboard-title">3. Numbers by journal, mailbox and person</h4>
    <p>How many messages were sent, how many people replied, how fast your team answered and who sent the emails.</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close the numbers' : 'Show the numbers'}</button>
    {open && <><div className="formgrid"><label>Days<select value={days} onChange={event => { const d = Number(event.target.value); choose(d, d > 14 ? 'day' : granularity) }}><option value={1}>Last day</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option></select></label>
      <label>Count by<select value={granularity} onChange={event => choose(days, event.target.value as 'day' | 'hour')}><option value="day">Day</option><option value="hour" disabled={days > 14}>Hour</option></select></label>
      <button type="button" onClick={() => void c.act('Download reply numbers', () => downloadBoard(c, query))}>Download as Excel</button></div>
      <Load resource={board}>{data => <>{data.mailboxes.length ? <div className="tablewrap" tabIndex={0}><table><caption>From <Time value={data.start} zone={c.zone} /> to <Time value={data.end} zone={c.zone} /></caption>
        <thead><tr><th>Mailbox</th><th>Sent</th><th>Not delivered</th><th>Replies</th><th>Reply rate</th><th>What they said</th><th>Answered automatically</th><th>Answered by a person</th><th>Waiting</th><th>Usual time to first answer</th></tr></thead>
        <tbody>{data.mailboxes.map(row => { const label = `${row.journal_name} · ${row.address}`; return <Row key={row.mailbox_id} row={row} label={label} open={what => setMessages(drill(data, row, what, label))} /> })}<Row row={data.totals} label="All mailboxes" open={what => setMessages(drill(data, data.totals, what, 'all mailboxes'))} /></tbody></table>
        <p>Automatic answers are switched off, so that column stays 0.</p>
        {data.trend.length > 0 && <table><caption>By {data.granularity} ({data.time_zone ?? 'UTC'})</caption><thead><tr><th>Start</th><th>Sent</th><th>Replies</th></tr></thead><tbody>{data.trend.map(point => <tr key={point.start}><td><Time value={point.start} zone={c.zone} /></td><td>{point.sent}</td><td>{point.replies}</td></tr>)}</tbody></table>}</div>
        : <Empty>No mailboxes yet. Add one under Settings.</Empty>}<PersonFigures c={c} board={data} /></>}</Load>
      {messages && <InboxList context={c} filter={messages} close={() => setMessages(undefined)} />}</>}
  </section>
}

const queues: [Item['status'], string, string][] = [
  ['open', 'Waiting for an answer', 'No replies are waiting.'],
  ['replied', 'Answered', 'No answered replies yet.'],
  ['closed', 'No answer needed', 'Nothing here yet.'],
]
function Waiting({ c, item, people }: { c: Context; item: Item; people?: Person[] }) {
  const [reading, setReading] = useState(false)
  const to = (status: Item['status'], assignee = item.assignee_id) => void changeItem(c, item, status, assignee)
  return <><tr>
    <td><Time value={item.received_at} zone={c.zone} /><br /><small>{duration(item.age_seconds)} ago</small></td>
    <td>{item.from_address ?? 'Not known'}</td>
    <td>{item.subject || '(no subject)'} <button type="button" aria-expanded={reading} onClick={() => setReading(!reading)}>{reading ? 'Close' : 'Read'}</button></td>
    <td>{bucketName(item.bucket)}{item.suggested_bucket && item.suggested_bucket !== item.bucket && <><br /><small>Maybe: {bucketName(item.suggested_bucket)}</small></>}</td>
    <td>{item.assignee_id === null ? 'Nobody yet' : personLabel(people, item.assignee_id, c.identity)}</td>
    {c.can('inbox.check') && <td><div className="actions">{item.assignee_id !== c.identity && <button type="button" onClick={() => to(item.status, c.identity)}>I will take it</button>}
      {item.status === 'open' ? <><button type="button" onClick={() => to('replied')}>I answered it</button><button type="button" onClick={() => to('closed')}>No answer needed</button></> : <button type="button" onClick={() => to('open')}>Put back</button>}</div></td>}
  </tr>{reading && <tr><td colSpan={6}><MessageText c={c} id={item.inbound_message_id} /></td></tr>}</>
}

export function AttentionQueue({ context: c }: { context: Context }) {
  const [status, setStatus] = useState<Item['status']>('open')
  const items = useResource<Item[]>(c.scope, `/attention?status=${status}`, c.revision)
  const people = usePeople(c)
  const [, title, none] = queues.find(([value]) => value === status)!
  return <section className="attention" aria-labelledby="attention-title"><h4 id="attention-title">1. Replies to answer</h4>
    <p>These replies need a person. The oldest comes first. Answer from your own mailbox, then mark it here so nobody answers twice.</p>
    <label>Show<select value={status} onChange={event => setStatus(event.target.value as Item['status'])}>{queues.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    <Load resource={items}>{list => list.length ? <div className="tablewrap" tabIndex={0}><table><caption>{title}: {list.length}</caption><thead><tr><th>Came in</th><th>From</th><th>Subject</th><th>What it is about</th><th>Who has it</th>{c.can('inbox.check') && <th>Action</th>}</tr></thead><tbody>{list.map(item => <Waiting key={item.id + item.revision} c={c} item={item} people={people.data} />)}</tbody></table></div> : <Empty>{none}</Empty>}</Load>
  </section>
}
