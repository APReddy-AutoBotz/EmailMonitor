import { acceptedSelection, selectionExport } from './selectionHandoff'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ApiError, ApiScope, errorMessage, sessionRequest } from './client'
import { currentBrand } from './branding'
import { optionalRuntimeProfile, RuntimeProfileNotice, type RuntimeProfile } from './runtimeProfile'
import { validatedSession } from './session'
import type { Membership, Organization, Session, TenantConfiguration } from './models'
import { Load, useResource, type Context } from './ui'
import { OpenAccessWorkspace } from './openAccess'
import { Templates } from './templates'
import { DigestPanel } from './digest'
import { DecisionSettingsPanel } from './decisionSettings'
import { UsageStatementPanel } from './usageStatement'
import { UsageAlert } from './usageAlert'
import { AttentionQueue, ReplyDashboard } from './replies'
import { InboxScreen } from './inbox'
import { Campaigns } from './campaigns'
import { Mailboxes } from './mailboxes'
import { SenderDetails } from './senderDetails'
import { Dashboard, Wizard, Jobs, Contacts, Exports, Sources, UsageView, AuditView, SettingsView, type ContactFilters } from './views'
const screens = ['Dashboard', 'Open Access', 'New extraction', 'Jobs', 'Contacts', 'Review queue', 'Inbox', 'Exports', 'Templates', 'Sources', 'Usage', 'Audit', 'Settings'] as const
export type Screen = typeof screens[number]
export default function App() {
  const [session, setSession] = useState<Session>(), [error, setError] = useState<string>(), [loading, setLoading] = useState(true), [attempt, setAttempt] = useState(0), [selected, setSelected] = useState('')
  const [runtimeProfile, setRuntimeProfile] = useState<RuntimeProfile>()
  const [callback] = useState(() => typeof window === 'undefined' ? null : window.location.pathname === '/auth/complete' ? new URLSearchParams(window.location.search) : null)
  const complete = useRef(false)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError(undefined); setRuntimeProfile(undefined)
    sessionRequest<unknown>('/auth/session', controller.signal).then(value => {
      const data = validatedSession(value)
      if (controller.signal.aborted) return
      void optionalRuntimeProfile(controller.signal).then(profile => { if (!controller.signal.aborted) setRuntimeProfile(profile) })
      setSession(data); setSelected(current => data.memberships.some(m => m.organization_id === current) ? current : data.memberships[0]?.organization_id ?? '')
    }).catch((failure: unknown) => { if (!controller.signal.aborted) { setSession(undefined); setSelected(''); setError(errorMessage(failure)) } }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [attempt])
  const expired = () => { setRuntimeProfile(undefined); setSession(undefined); setSelected(''); setError('Your session ended. Sign in again.') }
  const finishLogin = async () => {
    if (complete.current || !callback) return
    complete.current = true; setLoading(true)
    const state = callback.get('state'), code = callback.get('code')
    window.history.replaceState(null, '', '/')
    try {
      if (!state || state.length > 256 || !code || code.length > 4096) throw new ApiError(0, 'Invalid sign-in response. Start a new sign-in.')
      await sessionRequest('/auth/callback?' + new URLSearchParams({ state, code }))
      setAttempt(value => value + 1)
    } catch (failure) { setError(errorMessage(failure)); setLoading(false) }
  }
  return <><a className="skip" href="#main">Skip to workspace</a><header className="topbar"><div><p className="eyebrow">Academic contact research</p><h1>EmailMonitor</h1></div><span className="environment">Synthetic offline environment</span></header>
    <div className="environment-note" role="note">Authored fixtures only. No live acquisition, email sending, mailbox verification, external AI or production activation.</div>
    {!session ? <main id="main" className="signin"><h2>Operator workspace</h2>{loading && <p role="status">Checking the current session…</p>}{error && <p role="alert" className="error">{error}</p>}
      <p>Connect the documented synthetic service and its configured test identity provider. No demo contacts are inserted by this interface.</p>
      {callback && !complete.current && <button onClick={() => void finishLogin()}>Complete sign-in</button>}
      <a className="button" href="/api/v1/auth/start">Sign in with configured identity</a> <button onClick={() => setAttempt(v => v + 1)} disabled={loading}>Retry connection</button></main>
      : <><div className="sessionbar"><label>Active organization <select aria-label="Active organization" value={selected} onChange={event => { setSelected(event.target.value); setAttempt(v => v + 1) }}>
        {session.memberships.map((membership, index) => <option key={membership.organization_id} value={membership.organization_id}>Organization {index + 1} · {membership.organization_id.slice(0, 8)} · {membership.role}</option>)}</select></label><button onClick={async () => {
          try { const response = await fetch('/api/v1/auth/logout', { method: 'POST', credentials: 'same-origin', redirect: 'error', headers: { 'X-CSRF-Token': session.csrf_token } }); if (!response.ok) throw new ApiError(response.status, 'Sign-out could not be completed. Retry.'); expired() } catch (failure) { setError(errorMessage(failure)) }
        }}>Sign out</button></div>{error && <p role="alert">{error}</p>}
        <RuntimeProfileNotice profile={runtimeProfile} />
        {selected ? <OrganizationArea runtimeProfile={runtimeProfile} key={selected + session.identity_id + session.csrf_token} membership={session.memberships.find(m => m.organization_id === selected)!} session={session} expired={expired} /> : <main id="main"><h2>No authorized organizations</h2><p>Ask the organization owner for membership. No tenant data is available.</p></main>}</>}
    <footer>First author, corresponding author, observed email, article-local identity, accepted association, technical checks and outreach eligibility remain separate.</footer></>
}
function OrganizationArea({ membership, session, expired, runtimeProfile }: { runtimeProfile?: RuntimeProfile; membership: Membership; session: Session; expired: () => void }) {
  const [scope, setScope] = useState<ApiScope>(), [screen, setScreen] = useState<Screen>('Dashboard'), [job, setJob] = useState<string>(), [revision, setRevision] = useState(0), [notice, setNotice] = useState(''), [busy, setBusy] = useState('')
  const [confirmation, setConfirmation] = useState<{ title: string; detail: string; work: () => Promise<unknown> }>()
  const dialog = useRef<HTMLDialogElement>(null)
  const expiredRef = useRef(expired); expiredRef.current = expired
  useEffect(() => { const active = new ApiScope(membership.organization_id, session.csrf_token, () => expiredRef.current()); setScope(active); return () => active.close() }, [membership.organization_id, session.csrf_token])
  // Open in the same commit as the request, and let a queued close event from an earlier
  // confirmation clear state only while the dialog is really closed (never a reopened one).
  useLayoutEffect(() => { if (confirmation && !dialog.current?.open) dialog.current?.showModal() }, [confirmation])
  const confirmationClosed = () => { if (!dialog.current?.open) setConfirmation(undefined) }
  if (!scope) return <main id="main"><p role="status">Opening current organization…</p></main>
  return <Workspace runtimeProfile={runtimeProfile} scope={scope} membership={membership} identity={session.identity_id} screen={screen} setScreen={setScreen} job={job} setJob={setJob} revision={revision} refresh={() => setRevision(v => v + 1)} notice={notice} setNotice={setNotice} busy={busy} setBusy={setBusy} confirm={setConfirmation}>
    <dialog ref={dialog} aria-labelledby="confirm-title" onClose={confirmationClosed}><h2 id="confirm-title">{confirmation?.title}</h2><p>Active organization: {membership.organization_id}</p><p>{confirmation?.detail}</p><div className="actions"><button autoFocus onClick={() => { dialog.current?.close(); setConfirmation(undefined) }}>Keep unchanged</button><button className="danger" disabled={!!busy} onClick={async () => {
      if (!confirmation) return
      setBusy(confirmation.title)
      try { await confirmation.work(); if (!scope.closed) { setNotice('Action completed. Current permissions are rechecked by the server.'); setRevision(v => v + 1) } }
      catch (failure) { if (!scope.closed) setNotice(errorMessage(failure)) }
      finally { if (!scope.closed) { setBusy(''); dialog.current?.close() } }
    }}>Confirm {confirmation?.title.toLowerCase()}</button></div></dialog>
  </Workspace>
}
type WorkspaceProps = { runtimeProfile?: RuntimeProfile; scope: ApiScope; membership: Membership; identity: string; screen: Screen; setScreen: (screen: Screen) => void; job?: string; setJob: (id?: string) => void; revision: number; refresh: () => void; notice: string; setNotice: (value: string) => void; busy: string; setBusy: (value: string) => void; confirm: (value: { title: string; detail: string; work: () => Promise<unknown> }) => void; children: React.ReactNode }
function Workspace(props: WorkspaceProps) {
  const [exportSelection, setExportSelection] = useState<ContactFilters>()
  const [filters, setFilters] = useState<Record<string, ContactFilters>>({
    contacts: { query: '', state: 'accepted', target: 'all', job: '' },
    review: { query: '', state: 'needs_review', target: 'all', job: '' },
  })
  const organization = useResource<Organization>(props.scope, '/', props.revision)
  const configuration = useResource<TenantConfiguration>(props.scope, '/configuration', props.revision)
  const brand = currentBrand(configuration.data, props.scope.organization)
  // Organization detail is the base resource; scoped paths intentionally require a trailing slash.
  const context: Context = { runtimeProfile: props.runtimeProfile, scope: props.scope, revision: props.revision, refresh: props.refresh, identity: props.identity, zone: organization.data?.timezone ?? 'UTC', can: capability => props.membership.capabilities.includes(capability), openJob: id => { props.setJob(id); props.setScreen('Jobs') },
    openAcceptedSelection: value => { const selection = acceptedSelection(value); if (!selection || props.scope.closed) return; setFilters(previous => ({ ...previous, contacts: selection })); props.setScreen('Contacts'); props.setNotice('Accepted contacts for these selectors; review-only and rejected rows are not carried.') },
    openExportSelection: value => { if (!props.membership.capabilities.includes('results.export') || props.scope.closed || !selectionExport(value)) return; setExportSelection(acceptedSelection(value)); props.setScreen('Exports'); props.setNotice('') },
    openJobContacts: (id, review, item) => { setFilters(previous => ({ ...previous, [review ? 'review' : 'contacts']: { query: '', state: review ? 'needs_review' : 'accepted', target: 'all', job: id, item } })); props.setScreen(review ? 'Review queue' : 'Contacts'); props.setNotice('') },
    confirm: (title, detail, work) => props.confirm({ title, detail, work }), act: async (label, work, success = 'Saved. Current organization data refreshed.') => {
      if (props.busy || props.scope.closed) return
      props.setBusy(label); props.setNotice('')
      try { await work(); if (!props.scope.closed) { props.setNotice(success); props.refresh() } }
      catch (failure) { if (!props.scope.closed) props.setNotice(errorMessage(failure)) }
      finally { if (!props.scope.closed) props.setBusy('') }
    } }
  return <div className="shell"><nav aria-label="Workspace">{screens.map(item => <button key={item} aria-current={item === props.screen ? 'page' : undefined} onClick={() => { setExportSelection(undefined); props.setScreen(item); props.setNotice('') }}>{item}</button>)}</nav><main id="main" className="workspace" aria-busy={!!props.busy}><div className="workspace-heading"><div><p className="eyebrow">{props.membership.role.replaceAll('_', ' ')} · {props.scope.organization}</p><Load resource={organization}>{org => <h2>{org.display_name}</h2>}</Load><h3>{props.screen}</h3>{brand.label && <p className="tenant-brand">{brand.label}</p>}</div><button onClick={props.refresh}>Refresh current view</button></div>
    {props.busy && <p role="status">{props.busy}…</p>}{props.notice && <p role="status" className="notice">{props.notice}</p>}
    {(props.screen === 'Dashboard' || props.screen === 'Usage') && <UsageAlert context={context} />}
    {props.screen === 'Dashboard' && <Dashboard context={context} navigate={props.setScreen} />}
    {props.screen === 'Dashboard' && <ReplyDashboard context={context} />}
    {props.screen === 'Dashboard' && <AttentionQueue context={context} />}
    {props.screen === 'Dashboard' && <DigestPanel context={context} />}
    {props.screen === 'Open Access' && <OpenAccessWorkspace context={context} />}
    {props.screen === 'New extraction' && <Wizard context={context} />}
    {props.screen === 'Jobs' && <Jobs context={context} selected={props.job} select={props.setJob} />}
    {(props.screen === 'Contacts' || props.screen === 'Review queue') && <Contacts key={props.screen} context={context} review={props.screen === 'Review queue'} filters={filters[props.screen === 'Review queue' ? 'review' : 'contacts']} setFilters={value => setFilters(previous => ({ ...previous, [props.screen === 'Review queue' ? 'review' : 'contacts']: value }))} />}
    {props.screen === 'Inbox' && <InboxScreen context={context} />}
    {props.screen === 'Inbox' && <DecisionSettingsPanel context={context} />}
    {props.screen === 'Exports' && <Exports key={JSON.stringify(exportSelection)} context={context} selection={exportSelection} />}
    {props.screen === 'Templates' && <Templates context={context} />}
    {props.screen === 'Templates' && <Campaigns context={context} />}
    {props.screen === 'Sources' && <Sources context={context} />}
    {props.screen === 'Usage' && <UsageView context={context} />}
    {props.screen === 'Usage' && <UsageStatementPanel context={context} />}
    {props.screen === 'Audit' && <AuditView context={context} />}
    {props.screen === 'Settings' && <SettingsView context={context} organization={organization} />}
    {props.screen === 'Settings' && <Mailboxes context={context} />}
    {props.screen === 'Settings' && <SenderDetails context={context} />}
    {props.children}</main></div>
}
