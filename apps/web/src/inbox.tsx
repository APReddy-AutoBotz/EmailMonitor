import { Fragment, useId, useState } from 'react'
import type { Mailbox } from './mailboxes'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-5.1 and WP-6.1: the stored inbox messages, read-only. Message text is shown as
// text only; nothing in it is followed, run or acted on.
export type Kind = 'reply' | 'bounce' | 'auto_reply' | 'other'
export type InboundSummary = {
  id: string; mailbox_id: string; message_id: string; received_at: string; from_address: string | null; subject: string
  kind: Kind; has_attachments: boolean; bounce_action: string | null; bounced_address: string | null; campaign_id: string | null; association_id: string | null
}
export type InboundMessage = InboundSummary & { body_text: string }
/** What a dashboard number opens: one mailbox (or all), one kind group, one period. */
export type InboxFilter = { mailbox_id: string | null; kinds: Kind[]; start: string; end: string; label: string }
const kindLabel: Record<Kind, string> = { reply: 'Reply', bounce: 'Not delivered', auto_reply: 'Automatic reply', other: 'New message' }

/** One list request per kind; the server filters by mailbox, kind and period. */
/** No kinds means every kind in one request. */
export function inboxPaths(filter: InboxFilter): string[] {
  return (filter.kinds.length ? filter.kinds : [null]).map(kind => {
    const query = new URLSearchParams({ start: filter.start, end: filter.end, limit: '200' })
    if (kind) query.set('kind', kind)
    if (filter.mailbox_id) query.set('mailbox_id', filter.mailbox_id)
    return '/inbox?' + query.toString()
  })
}
export const periods = [1, 7, 30, 90] as const
/** The Inbox screen's filter: the last `days` days up to the next whole hour. */
export function screenFilter(mailbox: string, kind: Kind | '', days: number, now: Date): InboxFilter {
  const end = new Date(Math.ceil(now.getTime() / 3600000) * 3600000)
  const start = new Date(end.getTime() - days * 86400000)
  return { mailbox_id: mailbox || null, kinds: kind ? [kind] : [], start: start.toISOString(), end: end.toISOString(), label: kind ? kindLabel[kind].toLowerCase() : 'all messages' }
}

/** The text of one stored message, as text only. */
export function MessageText({ c, id }: { c: Context; id: string }) {
  const message = useResource<InboundMessage>(c.scope, `/inbox/${uid(id)}`, c.revision)
  return <Load resource={message}>{m => <figure className="message-text"><figcaption>{m.subject || '(no subject)'} · {m.from_address ?? 'sender not known'} · <Time value={m.received_at} zone={c.zone} /></figcaption>
    <p className="field-hint">Shown as it came in. The app never follows links or instructions in a message.</p><pre>{m.body_text}</pre></figure>}</Load>
}

function List({ c, path }: { c: Context; path: string }) {
  const rows = useResource<InboundSummary[]>(c.scope, path, c.revision)
  return <Load resource={rows}>{data => <Rows c={c} data={data} />}</Load>
}

function Rows({ c, data }: { c: Context; data: InboundSummary[] }) {
  const [shown, setShown] = useState<string>()
  return data.length ? <>{data.map(row => <Fragment key={row.id}><tr><td><Time value={row.received_at} zone={c.zone} /></td><td>{row.from_address ?? '—'}</td><td>{row.subject || '(no subject)'}{row.has_attachments ? ' (has attachments)' : ''}</td><td>{kindLabel[row.kind]}{row.bounced_address ? ` (${row.bounced_address})` : ''}</td><td>{row.campaign_id ? 'Yes' : 'No'}</td><td><button type="button" aria-expanded={shown === row.id} onClick={() => setShown(shown === row.id ? undefined : row.id)}>{shown === row.id ? 'Close' : 'Read'}</button></td></tr>{shown === row.id && <tr><td colSpan={6}><MessageText c={c} id={row.id} /></td></tr>}</Fragment>)}</> : <tr><td colSpan={6}><Empty>No messages here for these days.</Empty></td></tr>
}

export function InboxList({ context: c, filter, close }: { context: Context; filter: InboxFilter; close?: () => void }) {
  const titleId = useId()
  return <section aria-labelledby={titleId} className="inbox"><h5 id={titleId}>Messages: {filter.label}</h5>
    <p>From <Time value={filter.start} zone={c.zone} /> to <Time value={filter.end} zone={c.zone} />. Newest first, at most 200 of each kind.</p>
    {close && <button type="button" onClick={close}>Close messages</button>}
    <div className="tablewrap" tabIndex={0}><table><thead><tr><th>Received</th><th>From</th><th>Subject</th><th>Kind</th><th>Answers a campaign</th><th>Message</th></tr></thead>
      <tbody>{inboxPaths(filter).map(path => <List key={path} c={c} path={path} />)}</tbody></table></div>
  </section>
}

/** WP-5.1: the Inbox screen. Read-only; checking a mailbox stays on the mailbox settings. */
export function InboxScreen({ context: c, now = () => new Date() }: { context: Context; now?: () => Date }) {
  const mailboxes = useResource<Mailbox[]>(c.scope, '/mailboxes', c.revision)
  const [mailbox, setMailbox] = useState(''), [kind, setKind] = useState<Kind | ''>(''), [days, setDays] = useState(7)
  const [filter, setFilter] = useState<InboxFilter>(() => screenFilter('', '', 7, now()))
  return <section aria-labelledby="inbox-screen-title"><h4 id="inbox-screen-title">2. All messages</h4>
    <p>Everything that came in to your mailboxes.</p>
    <form className="formgrid" onSubmit={event => { event.preventDefault(); setFilter(screenFilter(mailbox, kind, days, now())) }}>
      <label>Mailbox<select value={mailbox} onChange={event => setMailbox(event.target.value)}><option value="">All mailboxes</option>{mailboxes.data?.map(m => <option key={m.id} value={m.id}>{m.display_name ? `${m.display_name} <${m.address}>` : m.address}</option>)}</select></label>
      <label>Kind<select value={kind} onChange={event => setKind(event.target.value as Kind | '')}><option value="">All kinds</option>{(Object.keys(kindLabel) as Kind[]).map(k => <option key={k} value={k}>{kindLabel[k]}</option>)}</select></label>
      <label>Days<select value={days} onChange={event => setDays(Number(event.target.value))}>{periods.map(d => <option key={d} value={d}>{d === 1 ? 'Last day' : `Last ${d} days`}</option>)}</select></label>
      <button type="submit">Show messages</button>
    </form>
    <InboxList context={c} filter={filter} />
  </section>
}
