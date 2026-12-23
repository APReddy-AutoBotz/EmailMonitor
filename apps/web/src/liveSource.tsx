import { useState } from 'react'
import type { Policy, Source } from './models'
import { referenceInput } from './publisherHosts'
import { europePmcLiveSource } from './sourceSelection'
import { Empty, Load, Status, Time, useResource, type Context } from './ui'

// Document 125: an organization approves the live Europe PMC source for regular use. The
// server keeps the rules closed (sources/policy.py); this only fills in the four choices.
// Asking and approving are two steps, and neither turns the source on for the server.
export const europePmcHost = 'www.ebi.ac.uk', pmcCloudHost = 'pmc-oa-opendata.s3.amazonaws.com'
export type LiveChoices = { cloud: boolean; articles: number; days: 30 | 90 | 180; note: string }
const base = `/sources/${europePmcLiveSource}`

export function livePolicy(choices: LiveChoices, now = Date.now()) {
  const note = referenceInput(choices.note)
  if (!note) throw new Error('Enter a note for the approval: letters, digits, - or _ only.')
  if (!Number.isInteger(choices.articles) || choices.articles < 1 || choices.articles > 500) throw new Error('Choose between 1 and 500 articles.')
  if (![30, 90, 180].includes(choices.days)) throw new Error('Choose how long the approval lasts.')
  return {
    execution_mode: 'live', purpose: 'academic_contact_research',
    allowed_hosts: choices.cloud ? [europePmcHost, pmcCloudHost] : [europePmcHost],
    allowed_operations: ['search', 'fetch_xml', 'extract_contacts', 'retain_excerpt', 'export_contacts'],
    permission_reference: note, credential_reference: null,
    allowed_regions: ['provider-hosted'], robots_handling: 'provider_api_terms',
    limits: { max_concurrent_requests: 1, min_request_interval_seconds: 1, max_articles_per_job: choices.articles },
    retention: { raw_hours: 0, excerpt_days: 30, contact_days: 90 },
    export_contacts_allowed: true, valid_until: new Date(now + choices.days * 86400000).toISOString(),
  }
}
export function liveTurnedOn(sources: Source[] | undefined) {
  return !!sources?.some(source => source.source_id === europePmcLiveSource && source.enabled === true && source.execution_mode === 'live')
}
const ended = (state: string) => ['revoked', 'expired'].includes(state)
/** What the server holds, in words. Read from its rules, never from the form. */
export function liveRules(policy: Policy): string {
  const limits = policy.limits as { max_articles_per_job?: number } | undefined, kept = policy.retention as { excerpt_days?: number; contact_days?: number } | undefined
  const hosts = policy.allowed_hosts.map(host => host === europePmcHost ? 'Europe PMC' : host === pmcCloudHost ? 'the PubMed Central download service' : host).join(' and ')
  return `Reads ${hosts}. At most ${limits?.max_articles_per_job ?? 'an unknown number of'} articles in one search. Quoted text is kept for ${kept?.excerpt_days ?? '?'} days and contacts for ${kept?.contact_days ?? '?'} days. Note: ${String(policy.permission_reference ?? 'none')}.`
}
export function askLive(c: Context, current: Policy | undefined, choices: LiveChoices) {
  const policy = livePolicy(choices)
  const ask = () => c.scope.write(base + '/policies', { expected_version: current?.version ?? 0, policy })
  // New rules replace the ones in force at once, so that needs a second look.
  if (current?.state === 'approved') return c.confirm('Replace the approval', 'The approval in force ends now. Searches of Europe PMC stop until the new rules are approved, and downloads of its contacts may stop too.', ask)
  void c.act('Ask for approval of Europe PMC', ask, 'Asked. Read the rules below and approve them.')
}
export function moveLive(c: Context, current: Policy, state: 'approved' | 'revoked') {
  const work = () => c.scope.write(base + '/policy-state', { expected_version: current.version, expected_revision: current.row_version, state })
  if (state === 'approved') {
    if (current.state !== 'pending_review') throw new Error('Only new rules can be approved.')
    return c.confirm('Approve Europe PMC', `${liveRules(current)} Ends on ${current.valid_until.slice(0, 10)} (UTC). After this, your team can start searches that read these real websites. Nothing starts by itself.`, work)
  }
  if (ended(current.state)) throw new Error('Already ended.')
  c.confirm('Withdraw Europe PMC', 'Searches of Europe PMC that still run stop, and older files with its contacts stop working. To use it again, someone must ask again.', work)
}

function AskForm({ c, current }: { c: Context; current: Policy | undefined }) {
  const [choices, setChoices] = useState<LiveChoices>({ cloud: false, articles: 500, days: 90, note: '' }), [problem, setProblem] = useState('')
  const set = (patch: Partial<LiveChoices>) => setChoices(value => ({ ...value, ...patch }))
  return <form aria-label="Ask for approval of Europe PMC" onSubmit={event => { event.preventDefault(); setProblem(''); try { askLive(c, current, choices) } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    <div className="formgrid"><label>Read articles from<select value={choices.cloud ? 'cloud' : 'europe-pmc'} onChange={event => set({ cloud: event.target.value === 'cloud' })}><option value="europe-pmc">Europe PMC</option><option value="cloud">PubMed Central download service</option></select></label>
      <label>Most articles in one search<input type="number" min={1} max={500} step={1} required value={choices.articles} onChange={event => set({ articles: event.target.valueAsNumber })} /></label>
      <label>Approval lasts<select value={choices.days} onChange={event => set({ days: Number(event.target.value) as LiveChoices['days'] })}><option value={30}>30 days</option><option value={90}>90 days</option><option value={180}>180 days</option></select></label>
      <label>Note, such as who decided this<input required maxLength={100} placeholder="owner-decision-2026-12" value={choices.note} onChange={event => set({ note: event.target.value })} /></label></div>
    {choices.cloud && <p className="notice">Choose this only if the person who runs your server has set up the download service. Otherwise every article fails. The search itself still uses Europe PMC.</p>}
    <p>One request at a time, at most one a second. Full articles are not kept. Quoted text is kept for 30 days and contacts for 90 days.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    <button type="submit">Ask for approval</button></form>
}
export function LiveRules({ c, policies }: { c: Context; policies: Policy[] }) {
  const current = policies[0], manage = c.can('source.policy.manage')
  return <>{current ? <><Status value={current.state} /><p>{liveRules(current)}</p><p>Version {current.version}. {current.state === 'expired' ? 'Ended' : 'Ends'} <Time value={current.valid_until} zone={c.zone} /></p></> : <Empty>Not approved yet.</Empty>}
    {manage ? <>{current && !ended(current.state) && <div className="actions">{current.state === 'pending_review' && <button type="button" onClick={() => moveLive(c, current, 'approved')}>Approve these rules</button>}<button type="button" className="danger" onClick={() => moveLive(c, current, 'revoked')}>Withdraw</button></div>}
      {current && !ended(current.state) ? <details><summary>{current.state === 'approved' ? 'Change or renew the approval' : 'Ask for other rules instead'}</summary><AskForm c={c} current={current} /></details> : <AskForm c={c} current={current} />}</>
      : <p>Only an owner or a data steward can approve this source.</p>}</>
}
export function LiveSource({ context: c, sources }: { context: Context; sources: Source[] | undefined }) {
  // Loads only when opened, so the page makes no extra request. It stays mounted while the
  // list of sources loads again after an action, or it would close itself.
  const [open, setOpen] = useState(false), on = liveTurnedOn(sources)
  const policies = useResource<Policy[]>(c.scope, open && on ? base + '/policies' : null, c.revision)
  return <section aria-labelledby="live-source-title"><h4 id="live-source-title">Europe PMC, real articles</h4>
    {!sources ? <p>Checking whether this source is turned on.</p> : on ? <><p>Open access articles from a real website. Searches can read them only while an approval is in force. A person must still confirm every contact.</p>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close the approval' : 'Show the approval'}</button>
      {open && <Load resource={policies}>{data => <LiveRules c={c} policies={data} />}</Load>}</>
      : <p>Not turned on for your organization. The person who runs your server must do that first; it cannot be done here.</p>}
  </section>
}
