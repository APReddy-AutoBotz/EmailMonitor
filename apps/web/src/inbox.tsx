import { useState } from 'react'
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
const kindLabel: Record<Kind, string> = { reply: 'Reply', bounce: 'Bounce', auto_reply: 'Automatic reply', other: 'New message' }

/** One list request per kind; the server filters by mailbox, kind and period. */
export function inboxPaths(filter: InboxFilter): string[] {
  return filter.kinds.map(kind => {
    const query = new URLSearchParams({ kind, start: filter.start, end: filter.end, limit: '200' })
    if (filter.mailbox_id) query.set('mailbox_id', filter.mailbox_id)
    return '/inbox?' + query.toString()
  })
}

function Detail({ c, id }: { c: Context; id: string }) {
  const message = useResource<InboundMessage>(c.scope, `/inbox/${uid(id)}`, c.revision)
  return <Load resource={message}>{m => <figure className="inbound-message"><figcaption>{m.subject || '(no subject)'} · {m.from_address ?? 'unknown sender'} · <Time value={m.received_at} zone={c.zone} /></figcaption>
    <p className="field-hint">Shown as received. Nothing in a message is followed or acted on.</p><pre>{m.body_text}</pre></figure>}</Load>
}

function List({ c, path }: { c: Context; path: string }) {
  const rows = useResource<InboundSummary[]>(c.scope, path, c.revision)
  return <Load resource={rows}>{data => <Rows c={c} data={data} />}</Load>
}

function Rows({ c, data }: { c: Context; data: InboundSummary[] }) {
  const [shown, setShown] = useState<string>()
  return data.length ? <>{data.map(row => <tr key={row.id}><td><Time value={row.received_at} zone={c.zone} /></td><td>{row.from_address ?? '—'}</td><td>{row.subject || '(no subject)'}{row.has_attachments ? ' 📎' : ''}</td><td>{kindLabel[row.kind]}{row.bounced_address ? ` (${row.bounced_address})` : ''}</td><td>{row.campaign_id ? 'Campaign reply' : '—'}</td><td><button type="button" aria-expanded={shown === row.id} onClick={() => setShown(shown === row.id ? undefined : row.id)}>{shown === row.id ? 'Hide' : 'Show'}</button>{shown === row.id && <Detail c={c} id={row.id} />}</td></tr>)}</> : <tr><td colSpan={6}><Empty>No messages of this kind.</Empty></td></tr>
}

export function InboxList({ context: c, filter, close }: { context: Context; filter: InboxFilter; close: () => void }) {
  return <section aria-labelledby="inbox-title" className="inbox"><h5 id="inbox-title">Messages: {filter.label}</h5>
    <p>From <Time value={filter.start} zone={c.zone} /> to <Time value={filter.end} zone={c.zone} />, newest first, at most 200 of each kind.</p>
    <button type="button" onClick={close}>Close messages</button>
    <div className="tablewrap" tabIndex={0}><table><thead><tr><th>Received</th><th>From</th><th>Subject</th><th>Kind</th><th>Linked</th><th>Text</th></tr></thead>
      <tbody>{inboxPaths(filter).map(path => <List key={path} c={c} path={path} />)}</tbody></table></div>
  </section>
}
