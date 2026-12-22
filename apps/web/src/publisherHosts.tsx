import { useState } from 'react'
import { Empty, Load, Status, Time, uid, useResource, type Context } from './ui'

export type PublisherHost = {
  id: string; organization_id: string; host: string; state: 'requested' | 'approved' | 'revoked'
  requested_at: string; approved_at: string | null; approval_reference: string | null; revoked_at: string | null; row_version: number
}

// Same shape the server accepts (publisher_policy.normalise_host): an exact lower-case
// host name, no scheme, path, port or wildcard. The server checks again.
const HOST = /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/
const REFERENCE = /^[A-Za-z0-9_-]{1,100}$/
export const hostInput = (value: string) => { const host = value.trim().toLowerCase(); return HOST.test(host) ? host : undefined }
export const referenceInput = (value: string) => { const reference = value.trim(); return REFERENCE.test(reference) ? reference : undefined }

export function requestHost(c: Context, value: string) {
  const host = hostInput(value)
  if (!host) throw new Error('Enter the exact website name, such as bg.copernicus.org.')
  return c.act('Ask for a publisher website', () => c.scope.write('/publisher-hosts', { host }), 'Asked. An owner or admin must approve it before anything is read.')
}
export function approveHost(c: Context, row: PublisherHost, value: string) {
  const reference = referenceInput(value)
  if (!reference) throw new Error('Enter a note for the approval: letters, digits, - or _ only.')
  if (row.state !== 'requested') throw new Error('Only a pending request can be approved.')
  c.confirm('Approve publisher website', `Approve ${row.host} for this organization, with the note ${reference}. Searches may then read its article pages. The server must also allow this website, and we follow its robots.txt and read slowly.`,
    () => c.scope.write(`/publisher-hosts/${uid(row.id)}/approve`, { reference, expected_revision: row.row_version }))
}
export function revokeHost(c: Context, row: PublisherHost) {
  if (row.state === 'revoked') throw new Error('Already withdrawn.')
  c.confirm('Withdraw publisher website', `Stop reading ${row.host} for this organization. This is final. To use it again, someone must ask again.`,
    () => c.scope.write(`/publisher-hosts/${uid(row.id)}/revoke`, { expected_revision: row.row_version }))
}

export function PublisherHosts({ context: c }: { context: Context }) {
  // The list loads only when asked for, so the Sources screen makes no extra request.
  const [open, setOpen] = useState(false)
  const hosts = useResource<PublisherHost[]>(c.scope, open ? '/publisher-hosts' : null, c.revision)
  const [host, setHost] = useState(''), [references, setReferences] = useState<Record<string, string>>({}), [problem, setProblem] = useState('')
  const approver = c.can('publisher_host.approve'), requester = c.can('source.acquire')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <section aria-labelledby="publisher-hosts-title"><h4 id="publisher-hosts-title">Publisher websites</h4>
    <p>The websites where searches may read article pages. A website is read only when it is approved here and the server allows it too. Approving it here does not change what the server allows.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    {requester ? <form onSubmit={event => { event.preventDefault(); guarded(() => requestHost(c, host)) }}><label>Website name<input value={host} maxLength={253} placeholder="bg.copernicus.org" onChange={event => setHost(event.target.value)} /></label><button type="submit">Ask for approval</button></form>
      : <p className="notice">Your role cannot ask for a website.</p>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close the list' : 'Show websites'}</button>
    {open && <Load resource={hosts}>{rows => rows.length ? <table><caption>Publisher websites of this organization</caption><thead><tr><th>Website</th><th>Status</th><th>Asked on</th><th>Note</th><th>Action</th></tr></thead><tbody>{rows.map(row => <tr key={row.id}>
      <td>{row.host}</td><td><Status value={row.state} /></td><td><Time value={row.requested_at} zone={c.zone} /></td><td>{row.approval_reference ?? '—'}</td>
      <td>{approver && row.state === 'requested' && <form onSubmit={event => { event.preventDefault(); guarded(() => approveHost(c, row, references[row.id] ?? '')) }}><label>Note (such as a ticket number)<input value={references[row.id] ?? ''} maxLength={100} onChange={event => setReferences(previous => ({ ...previous, [row.id]: event.target.value }))} /></label><button type="submit">Approve</button></form>}
        {approver && row.state !== 'revoked' && <button className="danger" onClick={() => guarded(() => revokeHost(c, row))}>Withdraw</button>}</td>
    </tr>)}</tbody></table> : <Empty>No websites yet.</Empty>}</Load>}
  </section>
}
