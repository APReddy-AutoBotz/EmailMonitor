import { useState } from 'react'
import { ApiError } from './client'
import { InboxList, type InboxFilter } from './inbox'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-5.4 and WP-6.1: the attention queue and the reply dashboard. Both load only when opened.
export type Numbers = {
  journal_id: string | null; journal_name: string | null; mailbox_id: string | null; address: string | null
  sent: number; bounced: number; replies: number; matched_replies: number; reply_rate: number | null
  buckets: Record<string, number>; auto_acknowledged: number; answered_by_person: number; waiting: number
  oldest_waiting_seconds: number | null; median_first_response_seconds: number | null
}
export type Board = { start: string; end: string; granularity: 'day' | 'hour'; time_zone?: string; mailboxes: Numbers[]; totals: Numbers; trend: { start: string; sent: number; replies: number }[] }
export type Item = {
  id: string; inbound_message_id: string; mailbox_id: string; journal_id: string; subject: string; from_address: string | null
  received_at: string; bucket: string | null; suggested_bucket: string | null; status: 'open' | 'replied' | 'closed'
  assignee_id: string | null; opened_at: string; first_response_at: string | null; revision: number; age_seconds: number
}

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
  return { mailbox_id: row.mailbox_id, kinds: what === 'replies' ? ['reply', 'other'] : ['bounce'], start: board.start, end: board.end, label: `${what === 'replies' ? 'replies' : 'bounces'} · ${label}` }
}
export function rate(value: number | null) { return value === null ? '—' : `${(value * 100).toFixed(1)}%` }

export function changeItem(c: Context, item: Item, status: Item['status'], assignee: string | null) {
  return c.act(status === item.status ? 'Assign item' : `Mark ${status}`, () => c.scope.write(`/attention/${uid(item.id)}`, { expected_revision: item.revision, status, assignee_id: assignee }))
}

async function downloadBoard(c: Context, query: string) {
  const response = await c.scope.response('/reply-dashboard.xlsx' + query)
  if (response.headers.get('content-type') !== 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet') throw new ApiError(0, 'Unexpected file format.')
  const object = URL.createObjectURL(await response.blob())
  try { const link = document.createElement('a'); link.href = object; link.download = 'reply-dashboard.xlsx'; link.click() }
  finally { setTimeout(() => URL.revokeObjectURL(object), 1000) }
}

function Row({ row, label, open }: { row: Numbers; label: string; open?: (what: 'replies' | 'bounced') => void }) {
  const buckets = Object.entries(row.buckets).sort((a, b) => b[1] - a[1]).map(([name, n]) => `${name.replaceAll('_', ' ')} ${n}`).join(', ')
  return <tr><th scope="row">{label}</th><td>{row.sent}</td><td>{open && row.bounced > 0 ? <button type="button" className="link" aria-label={`Show ${row.bounced} bounces for ${label}`} onClick={() => open('bounced')}>{row.bounced}</button> : row.bounced}</td><td>{open && row.replies > 0 ? <button type="button" className="link" aria-label={`Show ${row.replies} replies for ${label}`} onClick={() => open('replies')}>{row.replies}</button> : row.replies}</td><td>{rate(row.reply_rate)}</td><td>{buckets || '—'}</td><td>{row.auto_acknowledged}</td><td>{row.answered_by_person}</td><td>{row.waiting}{row.waiting > 0 && <> (oldest {duration(row.oldest_waiting_seconds)})</>}</td><td>{duration(row.median_first_response_seconds)}</td></tr>
}

export function ReplyDashboard({ context: c, now = () => new Date() }: { context: Context; now?: () => Date }) {
  const [open, setOpen] = useState(false), [days, setDays] = useState(7), [granularity, setGranularity] = useState<'day' | 'hour'>('day')
  const [query, setQuery] = useState(() => periodQuery(7, now(), 'day', c.zone)), [messages, setMessages] = useState<InboxFilter>()
  const board = useResource<Board>(c.scope, open ? '/reply-dashboard' + query : null, c.revision)
  const choose = (d: number, g: 'day' | 'hour') => { setDays(d); setGranularity(g); setQuery(periodQuery(d, now(), g, c.zone)); setMessages(undefined) }
  return <section className="reply-dashboard" aria-labelledby="reply-dashboard-title"><h4 id="reply-dashboard-title">Replies by journal and mailbox</h4>
    <p>Sent messages, bounces, replies and the people's work on them for a period. Automatic acknowledgements are not switched on, so that column stays 0.</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide reply numbers' : 'Show reply numbers'}</button>
    {open && <><div className="formgrid"><label>Period<select value={days} onChange={event => { const d = Number(event.target.value); choose(d, d > 14 ? 'day' : granularity) }}><option value={1}>Last day</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option></select></label>
      <label>Trend by<select value={granularity} onChange={event => choose(days, event.target.value as 'day' | 'hour')}><option value="day">Day</option><option value="hour" disabled={days > 14}>Hour</option></select></label>
      <button type="button" onClick={() => void c.act('Download reply numbers', () => downloadBoard(c, query))}>Download XLSX</button></div>
      <Load resource={board}>{data => data.mailboxes.length ? <div className="tablewrap" tabIndex={0}><table><caption>From <Time value={data.start} zone={c.zone} /> to <Time value={data.end} zone={c.zone} /></caption>
        <thead><tr><th>Mailbox</th><th>Sent</th><th>Bounced</th><th>Replies</th><th>Reply rate</th><th>Buckets</th><th>Auto-acknowledged</th><th>Answered by a person</th><th>Waiting</th><th>Median first response</th></tr></thead>
        <tbody>{data.mailboxes.map(row => { const label = `${row.journal_name} · ${row.address}`; return <Row key={row.mailbox_id} row={row} label={label} open={what => setMessages(drill(data, row, what, label))} /> })}<Row row={data.totals} label="All mailboxes" open={what => setMessages(drill(data, data.totals, what, 'all mailboxes'))} /></tbody></table>
        {data.trend.length > 0 && <table><caption>Trend by {data.granularity} ({data.time_zone ?? 'UTC'})</caption><thead><tr><th>Start</th><th>Sent</th><th>Replies</th></tr></thead><tbody>{data.trend.map(point => <tr key={point.start}><td><Time value={point.start} zone={c.zone} /></td><td>{point.sent}</td><td>{point.replies}</td></tr>)}</tbody></table>}</div>
        : <Empty>No mailboxes yet. Add one under Settings.</Empty>}</Load>
      {messages && <InboxList context={c} filter={messages} close={() => setMessages(undefined)} />}</>}
  </section>
}

export function AttentionQueue({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false), [status, setStatus] = useState<Item['status']>('open')
  const items = useResource<Item[]>(c.scope, open ? `/attention?status=${status}` : null, c.revision)
  const worker = c.can('inbox.check')
  return <section className="attention" aria-labelledby="attention-title"><h4 id="attention-title">Replies waiting for a person</h4>
    <p>Replies that rules or the decision provider could not settle, oldest first. Message text is shown as written and never acted on.</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide the queue' : 'Show the queue'}</button>
    {open && <><label>Status<select value={status} onChange={event => setStatus(event.target.value as Item['status'])}><option value="open">Open</option><option value="replied">Replied</option><option value="closed">Closed</option></select></label>
      <Load resource={items}>{list => list.length ? <table><caption>{list.length} {status} items</caption><thead><tr><th>Received</th><th>From</th><th>Subject</th><th>Bucket</th><th>Waiting</th><th>Assignee</th><th>Action</th></tr></thead><tbody>{list.map(item => <tr key={item.id + item.revision}>
        <td><Time value={item.received_at} zone={c.zone} /></td><td>{item.from_address ?? '—'}</td><td>{item.subject}</td>
        <td>{(item.bucket ?? 'undecided').replaceAll('_', ' ')}{item.suggested_bucket && item.suggested_bucket !== item.bucket && <small> (suggested {item.suggested_bucket.replaceAll('_', ' ')})</small>}</td>
        <td>{duration(item.age_seconds)}</td><td>{item.assignee_id === null ? 'Nobody' : item.assignee_id === c.identity ? 'You' : 'Someone else'}</td>
        <td>{worker && <>{item.assignee_id !== c.identity && <button type="button" onClick={() => void changeItem(c, item, item.status, c.identity)}>Assign to me</button>}
          {item.status === 'open' ? <><button type="button" onClick={() => void changeItem(c, item, 'replied', item.assignee_id)}>Mark replied</button><button type="button" onClick={() => void changeItem(c, item, 'closed', item.assignee_id)}>Close</button></> : <button type="button" onClick={() => void changeItem(c, item, 'open', item.assignee_id)}>Reopen</button>}</>}</td>
      </tr>)}</tbody></table> : <Empty>Nothing {status}.</Empty>}</Load></>}
  </section>
}
