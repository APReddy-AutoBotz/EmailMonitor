import { useState } from 'react'
import type { Contact, Page } from './models'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

// WP-4.2: message templates with numbered versions. Nothing on this screen sends email.
export const mergeFields = ['name', 'first_name', 'last_name', 'article_title', 'affiliation'] as const
export type TemplateVersion = { version: number; subject: string; body: string; merge_fields: string[]; created_at: string }
export type MessageTemplate = { id: string; organization_id: string; name: string; state: 'active' | 'archived'; current_version: number; created_at: string; row_version: number; current: TemplateVersion }
export type TemplatePreview = { template_id: string; version: number; association_id: string; recipient: string; subject: string; body: string; missing_fields: string[]; sends_nothing: true }

const placeholder = /\{\{\s*([^{}]*?)\s*\}\}/g
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/** The checks the server repeats: one-line subject, allowlisted merge fields, closed braces. */
export function templateInput(subject: string, body: string) {
  if (!subject.trim() || subject.length > 200) throw new Error('Enter a subject of 1 to 200 characters.')
  if (/[\u0000-\u001f\u007f]/.test(subject)) throw new Error('The subject must be one line.')
  if (!body.trim() || body.length > 20000) throw new Error('Write a message of 1 to 20,000 characters.')
  for (const part of [subject, body]) {
    for (const match of part.matchAll(placeholder)) if (!(mergeFields as readonly string[]).includes(match[1])) throw new Error(`We cannot fill in {{${match[1]}}}. Use one of: ${mergeFields.map(field => `{{${field}}}`).join(', ')}.`)
    const rest = part.replace(placeholder, '')
    if (rest.includes('{{') || rest.includes('}}')) throw new Error('A {{ is not closed with }}.')
  }
  return { subject, body }
}

export function createTemplate(c: Context, name: string, subject: string, body: string) {
  const trimmed = name.trim()
  if (!trimmed || trimmed.length > 100) throw new Error('Enter a name of 1 to 100 characters.')
  const checked = templateInput(subject, body)
  return c.act('Save message', () => c.scope.write('/templates', { name: trimmed, ...checked }), 'Message saved. Nothing was sent.')
}
export function newVersion(c: Context, row: MessageTemplate, subject: string, body: string) {
  const checked = templateInput(subject, body)
  return c.act('Save new version', () => c.scope.write(`/templates/${uid(row.id)}/versions`, { ...checked, expected_revision: row.row_version }), `Version ${row.current_version + 1} saved.`)
}
export function archiveTemplate(c: Context, row: MessageTemplate) {
  c.confirm('Remove message', `Remove "${row.name}" from the list. Campaigns that already use it keep their version.`, () => c.scope.write(`/templates/${uid(row.id)}/archive`, { expected_revision: row.row_version }))
}
export function previewTemplate(c: Context, row: MessageTemplate, batch: string, association: string) {
  if (!uuid.test(batch.trim()) || !uuid.test(association.trim())) throw new Error('Choose a confirmed contact.')
  return c.scope.write<TemplatePreview>(`/templates/${uid(row.id)}/preview`, { batch_id: batch.trim(), association_id: association.trim() })
}

const fieldNames: Record<string, string> = { name: 'full name', first_name: 'first name', last_name: 'last name', article_title: 'article title', affiliation: 'university or institute' }
const plainFields = (fields: string[]) => fields.map(field => fieldNames[field] ?? field).join(', ')

function Editor({ label, initial, submit }: { label: string; initial?: TemplateVersion; submit: (subject: string, body: string) => unknown }) {
  const [subject, setSubject] = useState(initial?.subject ?? ''), [body, setBody] = useState(initial?.body ?? '')
  return <div role="group" aria-label={label}>
    <label>Subject<input value={subject} maxLength={200} onChange={event => setSubject(event.target.value)} /></label>
    <label>Message<textarea value={body} maxLength={20000} rows={10} onChange={event => setBody(event.target.value)} /></label>
    <p>Press one to add it to the message. Each person gets their own details, taken from the article:</p>
    <div className="actions">{mergeFields.map(field => <button key={field} type="button" onClick={() => setBody(body + `{{${field}}}`)}>Add {fieldNames[field]}</button>)}</div>
    <button type="button" className="primary" onClick={() => submit(subject, body)}>{label}</button>
  </div>
}

/** Choose one of the latest confirmed contacts and see the message as that person would. */
function Preview({ c, row }: { c: Context; row: MessageTemplate }) {
  const contacts = useResource<Page<Contact>>(c.scope, '/contacts?' + new URLSearchParams({ state: 'accepted', author_target: 'all', query: '', limit: '25' }), c.revision)
  const [preview, setPreview] = useState<TemplatePreview>(), [problem, setProblem] = useState('')
  const show = async (contact?: Contact) => { setProblem(''); setPreview(undefined); if (!contact) return; try { setPreview(await previewTemplate(c, row, contact.batch_id, contact.association_id)) } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <div role="group" aria-label={`Preview ${row.name}`}>
    <Load resource={contacts}>{page => page.items.length ? <label>Show it as this contact would get it<select defaultValue="" onChange={event => void show(page.items[Number(event.target.value || -1)])}><option value="">Choose a contact</option>{page.items.map((contact, index) => <option key={contact.batch_id + contact.association_id} value={index}>{contact.author_name ?? 'No name'} ({contact.normalized_address ?? contact.raw_address})</option>)}</select></label> : <Empty>No confirmed contacts yet, so there is nobody to show it for.</Empty>}</Load>
    {problem && <p role="alert" className="error">{problem}</p>}
    {preview && <section aria-label="Preview"><p>This is only a preview. Nothing was sent.</p><p><strong>To:</strong> {preview.recipient}</p><p><strong>Subject:</strong> {preview.subject}</p><pre className="template-body">{preview.body}</pre>{preview.missing_fields.length > 0 && <p className="warning">The article does not give this person’s {plainFields(preview.missing_fields)}, so that place stays empty.</p>}</section>}
  </div>
}

function Row({ c, row, writer }: { c: Context; row: MessageTemplate; writer: boolean }) {
  const [editing, setEditing] = useState(false), [previewing, setPreviewing] = useState(false), [problem, setProblem] = useState('')
  const guarded = async (work: () => unknown) => { setProblem(''); try { await work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <details className="template"><summary>{row.name} <small>version {row.current_version}</small></summary>
    <p>Saved <Time value={row.current.created_at} zone={c.zone} /></p>
    <p><strong>Subject:</strong> {row.current.subject}</p>
    <pre className="template-body">{row.current.body}</pre>
    {row.current.merge_fields.length > 0 && <p>Filled in for each person: {plainFields(row.current.merge_fields)}.</p>}
    {problem && <p role="alert" className="error">{problem}</p>}
    <div className="actions"><button type="button" aria-expanded={previewing} onClick={() => setPreviewing(!previewing)}>{previewing ? 'Close preview' : 'Preview'}</button>
      {writer && <><button type="button" aria-expanded={editing} onClick={() => setEditing(!editing)}>{editing ? 'Close without saving' : 'Change'}</button><button type="button" className="danger" onClick={() => archiveTemplate(c, row)}>Remove</button></>}</div>
    {editing && <Editor label="Save as new version" initial={row.current} submit={(subject, body) => guarded(() => newVersion(c, row, subject, body))} />}
    {previewing && <Preview c={c} row={row} />}
  </details>
}

export function Templates({ context: c }: { context: Context }) {
  const [writing, setWriting] = useState(false), [name, setName] = useState(''), [problem, setProblem] = useState('')
  const rows = useResource<MessageTemplate[]>(c.scope, '/templates', c.revision)
  const writer = c.can('template.manage')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <section className="templates" aria-labelledby="templates-title"><h4 id="templates-title">1. Write your message</h4>
    <p>Write a message once and use it for many people. Saving a message does not send anything.</p>
    {writer && <button type="button" aria-expanded={writing} onClick={() => setWriting(!writing)}>{writing ? 'Close new message' : 'New message'}</button>}
    {writer && writing && <div role="group" aria-label="New message"><label>Name (only your team sees it)<input value={name} maxLength={100} onChange={event => setName(event.target.value)} /></label><Editor label="Save message" submit={(subject, body) => guarded(() => createTemplate(c, name, subject, body))} /></div>}
    {problem && <p role="alert" className="error">{problem}</p>}
    <Load resource={rows}>{data => data.length ? data.map(row => <Row key={row.id + row.row_version} c={c} row={row} writer={writer} />) : <Empty>No messages yet.</Empty>}</Load>
  </section>
}
