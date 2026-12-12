import { useState } from 'react'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-4.1: journals and their mailboxes. A secret is typed once and never shown again.
export type Journal = { id: string; name: string; state: 'active' | 'archived'; row_version: number }
export type Mailbox = {
  id: string; journal_id: string; address: string; display_name: string | null; connector: 'imap_smtp' | 'microsoft_graph' | 'gmail'
  imap_host: string | null; smtp_host: string | null; smtp_port: number | null; username: string | null
  state: 'needs_secret' | 'needs_check' | 'ready' | 'disabled'; last_check_at: string | null
  last_check: { login?: string; domain?: string; warnings?: string[] } | null; row_version: number; secret_stored: boolean
}
const connectors = { imap_smtp: 'IMAP and SMTP (password or app password)', microsoft_graph: 'Microsoft 365 (sign in with Microsoft)', gmail: 'Google Workspace or Gmail (sign in with Google, sending only)' } as const
const states = { needs_secret: 'Needs password', needs_check: 'Needs check', ready: 'Ready', disabled: 'Disabled' } as const
const warnings: Record<string, string> = {
  spf_missing: 'No SPF record for the domain.', spf_multiple_records: 'More than one SPF record.', spf_allows_any_sender: 'SPF allows any sender.',
  dmarc_missing: 'No DMARC record.', dmarc_policy_none: 'DMARC policy is "none".', dkim_missing: 'No DKIM key for that selector.',
  dkim_selector_not_given: 'DKIM not checked: give the selector from your mail provider.', dns_check_unavailable: 'DNS lookup is not set up on this server.', dns_lookup_failed: 'DNS lookup failed.',
}
const address = /^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/
const host = /^[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})+$/

export type MailboxForm = { journal_id: string; address: string; connector: Mailbox['connector']; imap_host: string; smtp_host: string; smtp_port: string; username: string }
/** The request body for a new mailbox; the address is the one the owner typed. */
export function mailboxInput(form: MailboxForm) {
  const typed = form.address.trim().toLowerCase()
  if (!form.journal_id) throw new Error('Choose a journal.')
  if (!address.test(typed)) throw new Error('Enter the mailbox address exactly.')
  if (form.connector !== 'imap_smtp') return { journal_id: form.journal_id, address: typed, connector: form.connector }
  const imap = form.imap_host.trim().toLowerCase(), smtp = form.smtp_host.trim().toLowerCase()
  if (!host.test(imap) || !host.test(smtp)) throw new Error('Enter the IMAP and SMTP server names, without https:// or a port.')
  if (!['465', '587'].includes(form.smtp_port)) throw new Error('SMTP port must be 465 or 587.')
  if (!form.username.trim()) throw new Error('Enter the user name.')
  return { journal_id: form.journal_id, address: typed, connector: form.connector, imap_host: imap, imap_port: 993, smtp_host: smtp, smtp_port: Number(form.smtp_port), username: form.username.trim() }
}
// Document 107: automatic inbox checks per mailbox, off until an owner or admin turns them on.
export type Schedule = {
  id: string; kind: 'inbox_check'; mailbox_id: string; every: '10_minutes' | 'hourly'; enabled: boolean
  next_due_at: string | null; last_run_at: string | null; last_outcome: string | null; revision: number; updated_at: string
}
const cadences = { '10_minutes': 'Every 10 minutes', hourly: 'Every hour' } as const
const outcomes: Record<string, string> = {
  completed: 'checked', mailbox_missing: 'mailbox not found', mailbox_not_ready: 'mailbox not ready (run the check first)',
  reading_off: 'reading mail is not switched on for this server', check_refused: 'check refused',
}
/** Turn automatic checks on or off, with the schedule's revision (0 before the first change). */
export function setSchedule(c: Context, mailbox: Mailbox, current: Schedule | undefined, every: Schedule['every'], enabled: boolean) {
  return c.act(enabled ? 'Turn on automatic checks' : 'Turn off automatic checks',
    () => c.scope.write('/schedules', { mailbox_id: mailbox.id, every, enabled, expected_revision: current?.revision ?? 0 }),
    enabled ? `Automatic checks on: ${cadences[every].toLowerCase()}. They run only when this server's scheduler is switched on. They read and sort mail and never send campaign mail.` : 'Automatic checks off.')
}
function Automatic({ c, row, schedule, manager }: { c: Context; row: Mailbox; schedule: Schedule | undefined; manager: boolean }) {
  const [every, setEvery] = useState<Schedule['every']>(schedule?.every ?? '10_minutes')
  const on = schedule?.enabled === true
  return <>
    {on ? cadences[schedule.every] : 'Off'}
    {schedule?.last_run_at && <>; last run <Time value={schedule.last_run_at} zone={c.zone} />{schedule.last_outcome ? `: ${outcomes[schedule.last_outcome] ?? schedule.last_outcome}` : ''}</>}
    {on && schedule.next_due_at && <>; next <Time value={schedule.next_due_at} zone={c.zone} /></>}
    {manager && row.state !== 'disabled' && <div role="group" aria-label={`Automatic checks for ${row.address}`}>
      {!on && <label>How often<select value={every} onChange={event => setEvery(event.target.value as Schedule['every'])}>{Object.entries(cadences).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>}
      <button type="button" onClick={() => void setSchedule(c, row, schedule, on ? schedule.every : every, !on)}>{on ? 'Turn off automatic checks' : 'Turn on automatic checks'}</button>
    </div>}
  </>
}

export function storeSecret(c: Context, row: Mailbox, secret: string) {
  if (!secret || secret.length > 1000) throw new Error('Enter the password or app password.')
  return c.act('Store password', () => c.scope.write(`/mailboxes/${uid(row.id)}/secret`, { secret, expected_revision: row.row_version }), 'Password stored encrypted. It will not be shown again.')
}
export function checkMailbox(c: Context, row: Mailbox, selector: string) {
  const dkim = selector.trim().toLowerCase()
  if (dkim && !/^[a-z0-9_-]{1,63}$/.test(dkim)) throw new Error('A DKIM selector is one word, such as selector1.')
  return c.act('Check mailbox', () => c.scope.write(`/mailboxes/${uid(row.id)}/check`, { expected_revision: row.row_version, ...(dkim ? { dkim_selector: dkim } : {}) }), 'Check finished. Nothing was sent.')
}

// Document 106: each organization registers its own Microsoft Entra app; the secret is
// typed once, stored encrypted and never shown again.
export type OAuthClient = { provider: string; client_id: string; directory: string; secret_stored: boolean; revision: number; updated_at: string }
export type OAuthClientForm = { client_id: string; directory: string; client_secret: string }
export function oauthClientInput(form: OAuthClientForm, revision: number) {
  const client_id = form.client_id.trim(), directory = (form.directory.trim() || 'organizations').toLowerCase()
  if (!/^[A-Za-z0-9._-]{8,200}$/.test(client_id)) throw new Error('Enter the application (client) ID exactly as Microsoft Entra shows it.')
  if (!/^[a-z0-9][a-z0-9.-]{0,63}$/.test(directory)) throw new Error('Enter the directory (tenant) ID or domain, or leave it empty for any work account.')
  if (form.client_secret.length < 8 || form.client_secret.length > 1000) throw new Error('Enter the client secret value (8 to 1000 characters).')
  return { provider: 'microsoft_graph', client_id, directory, client_secret: form.client_secret, expected_revision: revision }
}
const MICROSOFT_SIGN_IN = 'https://login.microsoftonline.com/'
/** Start the Microsoft sign-in for one mailbox; the browser goes to Microsoft and back. */
export async function startMicrosoftSignIn(c: Context, row: Mailbox, go: (url: string) => void = url => window.location.assign(url)) {
  const started = await c.scope.write<{ authorize_url: string }>(`/mailboxes/${uid(row.id)}/oauth/start`, undefined)
  if (!started.authorize_url.startsWith(MICROSOFT_SIGN_IN)) throw new Error('The sign-in address was not Microsoft\'s.')
  go(started.authorize_url)
}
// Decision D5, option A: each organization registers its own Google Cloud app. Gmail
// mailboxes only send (gmail.send); they are never read.
export function googleClientInput(form: { client_id: string; client_secret: string }, revision: number) {
  const client_id = form.client_id.trim()
  if (!/^[A-Za-z0-9._-]{8,200}$/.test(client_id) || !client_id.endsWith('.apps.googleusercontent.com')) throw new Error('Enter the OAuth client ID exactly as Google Cloud shows it (it ends in .apps.googleusercontent.com).')
  if (form.client_secret.length < 8 || form.client_secret.length > 1000) throw new Error('Enter the client secret (8 to 1000 characters).')
  return { provider: 'gmail', client_id, client_secret: form.client_secret, expected_revision: revision }
}
const GOOGLE_SIGN_IN = 'https://accounts.google.com/o/oauth2/'
/** Start the Google sign-in for one Gmail mailbox; the browser goes to Google and back. */
export async function startGoogleSignIn(c: Context, row: Mailbox, go: (url: string) => void = url => window.location.assign(url)) {
  const started = await c.scope.write<{ authorize_url: string }>(`/mailboxes/${uid(row.id)}/oauth/start`, undefined)
  if (!started.authorize_url.startsWith(GOOGLE_SIGN_IN)) throw new Error('The sign-in address was not Google\'s.')
  go(started.authorize_url)
}
function GoogleApp({ c }: { c: Context }) {
  const clients = useResource<OAuthClient[]>(c.scope, '/oauth-clients', c.revision)
  const [form, setForm] = useState({ client_id: '', client_secret: '' }), [problem, setProblem] = useState('')
  return <Load resource={clients}>{list => { const current = list.find(item => item.provider === 'gmail'); return <form aria-label="Google app" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = googleClientInput(form, current?.revision ?? 0); setForm({ ...form, client_secret: '' }); void c.act('Save Google app', () => c.scope.write('/oauth-clients', body), 'Google app saved. The secret is stored encrypted and will not be shown again.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    <p>{current ? <>Google app: client ID {current.client_id}{current.secret_stored ? ', secret stored' : ''}.</> : 'No Google app yet. Create an OAuth client in your own Google Cloud project with the redirect URI shown in the install guide, then enter it here. Gmail mailboxes only send; they are never read.'}</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    <label>OAuth client ID<input value={form.client_id} maxLength={200} onChange={event => setForm({ ...form, client_id: event.target.value })} /></label>
    <label>Client secret<input type="password" autoComplete="new-password" value={form.client_secret} maxLength={1000} onChange={event => setForm({ ...form, client_secret: event.target.value })} /></label>
    <button type="submit">{current ? 'Replace Google app' : 'Save Google app'}</button>
  </form> }}</Load>
}
function MicrosoftApp({ c }: { c: Context }) {
  const clients = useResource<OAuthClient[]>(c.scope, '/oauth-clients', c.revision)
  const [form, setForm] = useState<OAuthClientForm>({ client_id: '', directory: '', client_secret: '' }), [problem, setProblem] = useState('')
  return <Load resource={clients}>{list => { const current = list.find(item => item.provider === 'microsoft_graph'); return <form aria-label="Microsoft 365 app" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = oauthClientInput(form, current?.revision ?? 0); setForm({ ...form, client_secret: '' }); void c.act('Save Microsoft 365 app', () => c.scope.write('/oauth-clients', body), 'Microsoft 365 app saved. The secret is stored encrypted and will not be shown again.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    <p>{current ? <>Microsoft 365 app: client ID {current.client_id}, directory {current.directory}{current.secret_stored ? ', secret stored' : ''}.</> : 'No Microsoft 365 app yet. Register one in Microsoft Entra with the redirect URI shown in the install guide, then enter it here.'}</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    <label>Application (client) ID<input value={form.client_id} maxLength={200} onChange={event => setForm({ ...form, client_id: event.target.value })} /></label>
    <label>Directory (tenant) ID or domain<input value={form.directory} maxLength={64} placeholder="organizations" onChange={event => setForm({ ...form, directory: event.target.value })} /></label>
    <label>Client secret value<input type="password" autoComplete="new-password" value={form.client_secret} maxLength={1000} onChange={event => setForm({ ...form, client_secret: event.target.value })} /></label>
    <button type="submit">{current ? 'Replace Microsoft 365 app' : 'Save Microsoft 365 app'}</button>
  </form> }}</Load>
}

function Row({ c, row, manager, schedule, scheduler }: { c: Context; row: Mailbox; manager: boolean; schedule: Schedule | undefined; scheduler: boolean }) {
  const [secret, setSecret] = useState(''), [selector, setSelector] = useState(''), [problem, setProblem] = useState('')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <tr>
    <td>{row.address}</td><td>{connectors[row.connector]}</td><td>{states[row.state]}</td>
    <td>{row.last_check_at ? <><Time value={row.last_check_at} zone={c.zone} />: login {row.last_check?.login ?? 'not run'}{row.last_check?.warnings?.length ? <ul>{row.last_check.warnings.map(code => <li key={code} className="warning">{warnings[code] ?? code}</li>)}</ul> : ' and no DNS warnings'}</> : 'Not checked'}</td>
    <td><Automatic c={c} row={row} schedule={schedule} manager={scheduler} /></td>
    <td>{problem && <p role="alert" className="error">{problem}</p>}{manager && row.state !== 'disabled' && <>
      {row.connector === 'imap_smtp' && <label>Password or app password<input type="password" autoComplete="new-password" value={secret} onChange={event => setSecret(event.target.value)} /><button type="button" onClick={() => guarded(() => { const typed = secret; setSecret(''); return storeSecret(c, row, typed) })}>Store</button></label>}
      {row.connector === 'microsoft_graph' && <button type="button" onClick={() => { setProblem(''); startMicrosoftSignIn(c, row).catch(error => setProblem(error instanceof Error ? error.message : String(error))) }}>Sign in with Microsoft</button>}
      {row.connector === 'gmail' && <button type="button" onClick={() => { setProblem(''); startGoogleSignIn(c, row).catch(error => setProblem(error instanceof Error ? error.message : String(error))) }}>Sign in with Google</button>}
      <label>DKIM selector<input value={selector} maxLength={63} onChange={event => setSelector(event.target.value)} /></label>
      <button type="button" onClick={() => guarded(() => checkMailbox(c, row, selector))}>Run check</button>
      <button type="button" className="danger" onClick={() => c.confirm('Disable mailbox', `Disable ${row.address}. It cannot be used again; add it again to reconnect.`, () => c.scope.write(`/mailboxes/${uid(row.id)}/disable`, { expected_revision: row.row_version }))}>Disable</button>
    </>}</td>
  </tr>
}

export function Mailboxes({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false), [problem, setProblem] = useState(''), [journalName, setJournalName] = useState('')
  const [form, setForm] = useState<MailboxForm>({ journal_id: '', address: '', connector: 'imap_smtp', imap_host: '', smtp_host: '', smtp_port: '587', username: '' })
  const journals = useResource<Journal[]>(c.scope, open ? '/journals' : null, c.revision)
  const rows = useResource<Mailbox[]>(c.scope, open ? '/mailboxes' : null, c.revision)
  const schedules = useResource<Schedule[]>(c.scope, open ? '/schedules' : null, c.revision)
  const manager = c.can('mailbox.manage'), scheduler = c.can('schedule.manage')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  const set = (key: keyof MailboxForm) => (event: { target: { value: string } }) => setForm(previous => ({ ...previous, [key]: event.target.value }))
  return <section className="mailboxes" aria-labelledby="mailboxes-title"><h4 id="mailboxes-title">Journals and mailboxes</h4>
    <p>Each journal sends from and monitors its own mailboxes. Passwords are stored encrypted for this organization and are never shown again. The check logs in without sending anything and looks up SPF, DKIM and DMARC for the sending domain. Automatic checks read and sort new mail on a timer; they are off until an owner or admin turns them on.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide mailboxes' : 'Show mailboxes'}</button>
    {open && <>
      {manager && <MicrosoftApp c={c} />}
      {manager && <GoogleApp c={c} />}
      {manager && <div role="group" aria-label="Add a journal"><label>Journal name<input value={journalName} maxLength={200} onChange={event => setJournalName(event.target.value)} /></label><button type="button" onClick={() => guarded(() => { if (!journalName.trim()) throw new Error('Enter a journal name.'); return c.act('Add journal', () => c.scope.write('/journals', { name: journalName.trim() })) })}>Add journal</button></div>}
      <Load resource={journals}>{list => <>
        {manager && list.length > 0 && <div role="group" aria-label="Add a mailbox">
          <label>Journal<select value={form.journal_id} onChange={set('journal_id')}><option value="">Choose…</option>{list.map(j => <option key={j.id} value={j.id}>{j.name}</option>)}</select></label>
          <label>Mailbox address<input value={form.address} maxLength={320} onChange={set('address')} /></label>
          <label>Connection<select value={form.connector} onChange={set('connector')}>{Object.entries(connectors).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          {form.connector === 'imap_smtp' && <><label>IMAP server<input value={form.imap_host} onChange={set('imap_host')} /></label><label>SMTP server<input value={form.smtp_host} onChange={set('smtp_host')} /></label><label>SMTP port<select value={form.smtp_port} onChange={set('smtp_port')}><option value="587">587 (STARTTLS)</option><option value="465">465 (TLS)</option></select></label><label>User name<input value={form.username} onChange={set('username')} /></label></>}
          <button type="button" onClick={() => guarded(() => { const body = mailboxInput(form); return c.act('Add mailbox', () => c.scope.write('/mailboxes', body)) })}>Add mailbox</button>
        </div>}
        {!list.length && <Empty>No journals yet.</Empty>}
      </>}</Load>
      <Load resource={schedules}>{plans => <Load resource={rows}>{data => data.length ? <table><caption>Mailboxes for this organization</caption><thead><tr><th>Address</th><th>Connection</th><th>State</th><th>Last check</th><th>Automatic checks</th><th>Action</th></tr></thead><tbody>{data.map(row => { const schedule = plans.find(p => p.mailbox_id === row.id); return <Row key={row.id + row.row_version + '/' + (schedule?.revision ?? 0)} c={c} row={row} manager={manager} schedule={schedule} scheduler={scheduler} /> })}</tbody></table> : <Empty>No mailboxes yet.</Empty>}</Load>}</Load>
    </>}
  </section>
}
