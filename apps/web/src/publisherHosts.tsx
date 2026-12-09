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
  if (!host) throw new Error('Enter an exact host name, such as bg.copernicus.org.')
  return c.act('Request publisher host', () => c.scope.write('/publisher-hosts', { host }), 'Host requested. An owner or admin must approve it before anything is fetched.')
}
export function approveHost(c: Context, row: PublisherHost, value: string) {
  const reference = referenceInput(value)
  if (!reference) throw new Error('Enter an approval reference: letters, digits, - or _ only.')
  if (row.state !== 'requested') throw new Error('Only a pending request can be approved.')
  c.confirm('Approve publisher host', `Approve ${row.host} for this organization with reference ${reference}. Live jobs may then fetch its article pages, only if the host is also on the egress proxy allow list, and only within robots.txt and pace rules.`,
    () => c.scope.write(`/publisher-hosts/${uid(row.id)}/approve`, { reference, expected_revision: row.row_version }))
}
export function revokeHost(c: Context, row: PublisherHost) {
  if (row.state === 'revoked') throw new Error('Already revoked.')
  c.confirm('Revoke publisher host', `Revoke ${row.host} for this organization. Revocation is final: a new request is needed to use the host again.`,
    () => c.scope.write(`/publisher-hosts/${uid(row.id)}/revoke`, { expected_revision: row.row_version }))
}

export function PublisherHosts({ context: c }: { context: Context }) {
  // The list loads only when asked for, so the Sources screen makes no extra request.
  const [open, setOpen] = useState(false)
  const hosts = useResource<PublisherHost[]>(c.scope, open ? '/publisher-hosts' : null, c.revision)
  const [host, setHost] = useState(''), [references, setReferences] = useState<Record<string, string>>({}), [problem, setProblem] = useState('')
  const approver = c.can('publisher_host.approve'), requester = c.can('source.acquire')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <section aria-labelledby="publisher-hosts-title"><h4 id="publisher-hosts-title">Publisher hosts</h4>
    <p>Hosts this organization allows live jobs to fetch article landing pages from. A host is fetched only when it is approved here and is also on the owner-approved egress proxy allow list. Approving a host here never changes that list.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    {requester ? <form onSubmit={event => { event.preventDefault(); guarded(() => requestHost(c, host)) }}><label>Host name<input value={host} maxLength={253} placeholder="bg.copernicus.org" onChange={event => setHost(event.target.value)} /></label><button type="submit">Request host</button></form>
      : <p className="notice">Your role cannot request publisher hosts.</p>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide publisher hosts' : 'Show publisher hosts'}</button>
    {open && <Load resource={hosts}>{rows => rows.length ? <table><caption>Publisher host approvals for this organization</caption><thead><tr><th>Host</th><th>State</th><th>Requested</th><th>Reference</th><th>Action</th></tr></thead><tbody>{rows.map(row => <tr key={row.id}>
      <td>{row.host}</td><td><Status value={row.state} /></td><td><Time value={row.requested_at} zone={c.zone} /></td><td>{row.approval_reference ?? '—'}</td>
      <td>{approver && row.state === 'requested' && <form onSubmit={event => { event.preventDefault(); guarded(() => approveHost(c, row, references[row.id] ?? '')) }}><label>Approval reference<input value={references[row.id] ?? ''} maxLength={100} onChange={event => setReferences(previous => ({ ...previous, [row.id]: event.target.value }))} /></label><button type="submit">Approve</button></form>}
        {approver && row.state !== 'revoked' && <button className="danger" onClick={() => guarded(() => revokeHost(c, row))}>Revoke</button>}</td>
    </tr>)}</tbody></table> : <Empty>No publisher hosts requested for this organization.</Empty>}</Load>}
  </section>
}
