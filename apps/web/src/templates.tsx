import { useState } from 'react'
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
  if (!body.trim() || body.length > 20000) throw new Error('Enter a body of 1 to 20,000 characters.')
  for (const part of [subject, body]) {
    for (const match of part.matchAll(placeholder)) if (!(mergeFields as readonly string[]).includes(match[1])) throw new Error(`Unknown merge field {{${match[1]}}}. Use one of: ${mergeFields.join(', ')}.`)
    const rest = part.replace(placeholder, '')
    if (rest.includes('{{') || rest.includes('}}')) throw new Error('A merge field is not closed with }}.')
  }
  return { subject, body }
}

export function createTemplate(c: Context, name: string, subject: string, body: string) {
  const trimmed = name.trim()
  if (!trimmed || trimmed.length > 100) throw new Error('Enter a name of 1 to 100 characters.')
  const checked = templateInput(subject, body)
  return c.act('Save template', () => c.scope.write('/templates', { name: trimmed, ...checked }), 'Template saved. It sends nothing on its own.')
}
export function newVersion(c: Context, row: MessageTemplate, subject: string, body: string) {
  const checked = templateInput(subject, body)
  return c.act('Save new version', () => c.scope.write(`/templates/${uid(row.id)}/versions`, { ...checked, expected_revision: row.row_version }), `Version ${row.current_version + 1} saved.`)
}
export function archiveTemplate(c: Context, row: MessageTemplate) {
  c.confirm('Archive template', `Archive "${row.name}". It will no longer be listed; its versions are kept.`, () => c.scope.write(`/templates/${uid(row.id)}/archive`, { expected_revision: row.row_version }))
}
export function previewTemplate(c: Context, row: MessageTemplate, batch: string, association: string) {
  if (!uuid.test(batch.trim()) || !uuid.test(association.trim())) throw new Error('Enter the batch and association IDs of an accepted contact.')
  return c.scope.write<TemplatePreview>(`/templates/${uid(row.id)}/preview`, { batch_id: batch.trim(), association_id: association.trim() })
}

function Editor({ label, initial, submit }: { label: string; initial?: TemplateVersion; submit: (subject: string, body: string) => unknown }) {
  const [subject, setSubject] = useState(initial?.subject ?? ''), [body, setBody] = useState(initial?.body ?? '')
  return <div role="group" aria-label={label}>
    <label>Subject<input value={subject} maxLength={200} onChange={event => setSubject(event.target.value)} /></label>
    <label>Body<textarea value={body} maxLength={20000} rows={8} onChange={event => setBody(event.target.value)} /></label>
    <button type="button" onClick={() => submit(subject, body)}>{label}</button>
  </div>
}

function Row({ c, row, writer }: { c: Context; row: MessageTemplate; writer: boolean }) {
  const [editing, setEditing] = useState(false), [batch, setBatch] = useState(''), [association, setAssociation] = useState('')
  const [preview, setPreview] = useState<TemplatePreview>(), [problem, setProblem] = useState('')
  const guarded = async (work: () => unknown) => { setProblem(''); try { await work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <article className="template" aria-label={row.name}>
    <h5>{row.name} <small>version {row.current_version}, saved <Time value={row.current.created_at} zone={c.zone} /></small></h5>
    <p><strong>Subject:</strong> {row.current.subject}</p>
    <pre className="template-body">{row.current.body}</pre>
    <p>Merge fields: {row.current.merge_fields.length ? row.current.merge_fields.join(', ') : 'none'}</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    {writer && <><button type="button" aria-expanded={editing} onClick={() => setEditing(!editing)}>{editing ? 'Cancel new version' : 'New version'}</button><button type="button" className="danger" onClick={() => archiveTemplate(c, row)}>Archive</button></>}
    {editing && <Editor label="Save new version" initial={row.current} submit={(subject, body) => guarded(() => newVersion(c, row, subject, body))} />}
    <div role="group" aria-label={`Preview ${row.name}`}>
      <label>Batch ID<input value={batch} onChange={event => setBatch(event.target.value)} /></label>
      <label>Association ID<input value={association} onChange={event => setAssociation(event.target.value)} /></label>
      <button type="button" onClick={() => void guarded(async () => setPreview(await previewTemplate(c, row, batch, association)))}>Preview with this contact</button>
    </div>
    {preview && <section aria-label="Preview"><p>Preview only. Nothing was sent.</p><p><strong>To:</strong> {preview.recipient}</p><p><strong>Subject:</strong> {preview.subject}</p><pre className="template-body">{preview.body}</pre>{preview.missing_fields.length > 0 && <p className="warning">No published value for: {preview.missing_fields.join(', ')}. These are left blank.</p>}</section>}
  </article>
}

export function Templates({ context: c }: { context: Context }) {
  // The list loads only when asked for, so opening the screen makes no extra request.
  const [open, setOpen] = useState(false), [name, setName] = useState(''), [problem, setProblem] = useState('')
  const rows = useResource<MessageTemplate[]>(c.scope, open ? '/templates' : null, c.revision)
  const writer = c.can('template.manage')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <section className="templates" aria-labelledby="templates-title"><h4 id="templates-title">Message templates</h4>
    <p>Write the subject and body for outreach once and keep every version. Use only these merge fields: {mergeFields.map(field => `{{${field}}}`).join(', ')}. Values come from the published article record and are inserted as plain text. Templates send nothing; campaigns use them later, behind approval.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    {writer && <><label>Template name<input value={name} maxLength={100} onChange={event => setName(event.target.value)} /></label><Editor label="Save template" submit={(subject, body) => guarded(() => createTemplate(c, name, subject, body))} /></>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide templates' : 'Show templates'}</button>
    {open && <Load resource={rows}>{data => data.length ? data.map(row => <Row key={row.id + row.row_version} c={c} row={row} writer={writer} />) : <Empty>No templates yet.</Empty>}</Load>}
  </section>
}
