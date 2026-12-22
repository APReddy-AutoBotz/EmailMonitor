import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { archiveTemplate, createTemplate, newVersion, previewTemplate, templateInput, Templates, type MessageTemplate } from './templates'
import type { Context } from './ui'
const org = '00000000-0000-4000-8000-000000000001'
const id = '00000000-0000-4000-8000-000000000002'
const row: MessageTemplate = { id, organization_id: org, name: 'Invitation', state: 'active', current_version: 1, created_at: '2026-12-09T00:00:00Z', row_version: 1, current: { version: 1, subject: 'Hi {{name}}', body: 'Body', merge_fields: ['name'], created_at: '2026-12-09T00:00:00Z' } }
function setup(capabilities: string[] = ['template.manage']) {
  const scope = new ApiScope(org, 'synthetic-only'), confirm = vi.fn()
  const write = vi.spyOn(scope, 'write').mockResolvedValue(row)
  const act = vi.fn(async (_label: string, work: () => Promise<unknown>) => { await work() })
  const context: Context = { scope, can: cap => capabilities.includes(cap), confirm, act, refresh: vi.fn(), identity: 'synthetic-only', zone: 'UTC', revision: 0, openJob: vi.fn() }
  return { context, confirm, write }
}
describe('message templates screen', () => {
  it('accepts only allowlisted merge fields and a one-line subject', () => {
    expect(templateInput('Hi {{ first_name }}', '{{article_title}}')).toEqual({ subject: 'Hi {{ first_name }}', body: '{{article_title}}' })
    expect(() => templateInput('Hi {{email}}', 'b')).toThrow('cannot fill in {{email}}')
    expect(() => templateInput('Hi {{name', 'b')).toThrow('not closed')
    expect(() => templateInput('a\nb', 'b')).toThrow('one line')
    expect(() => templateInput('', 'b')).toThrow('subject')
  })
  it('saves a template for the active organization only', async () => {
    const s = setup(); await createTemplate(s.context, ' Invitation ', 'Hi {{name}}', 'Body')
    expect(s.write).toHaveBeenCalledExactlyOnceWith('/templates', { name: 'Invitation', subject: 'Hi {{name}}', body: 'Body' })
    expect(() => createTemplate(s.context, 'x', 'Hi {{password}}', 'b')).toThrow('cannot fill in'); expect(s.write).toHaveBeenCalledOnce()
  })
  it('saves a new version against the row revision and archives only after confirmation', async () => {
    const s = setup(); await newVersion(s.context, row, 'New {{last_name}}', 'Text')
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/templates/${id}/versions`, { subject: 'New {{last_name}}', body: 'Text', expected_revision: 1 })
    archiveTemplate(s.context, row); expect(s.write).toHaveBeenCalledOnce(); expect(s.confirm.mock.calls[0][1]).toContain('Invitation')
    await (s.confirm.mock.calls[0][2] as () => Promise<unknown>)()
    expect(s.write).toHaveBeenLastCalledWith(`/templates/${id}/archive`, { expected_revision: 1 })
  })
  it('previews only with exact contact identifiers', async () => {
    const s = setup(), batch = '00000000-0000-4000-8000-000000000003', association = '00000000-0000-4000-8000-000000000004'
    expect(() => previewTemplate(s.context, row, 'x', association)).toThrow('confirmed contact')
    await previewTemplate(s.context, row, ` ${batch} `, association)
    expect(s.write).toHaveBeenCalledExactlyOnceWith(`/templates/${id}/preview`, { batch_id: batch, association_id: association })
  })
  it('lists messages at once and hides writing from readers', () => {
    const reader = setup([]), html = renderToStaticMarkup(<Templates context={reader.context} />)
    expect(html).toContain('Write your message'); expect(html).not.toContain('New message'); expect(html).toContain('does not send anything')
    expect(renderToStaticMarkup(<Templates context={setup().context} />)).toContain('New message')
  })
})
