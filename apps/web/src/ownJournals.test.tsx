import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { journalName, journalSlug, OwnJournalField } from './ownJournals'
import { acceptedSelection, selectionExport, selectionSummary } from './selectionHandoff'

const heart = { id: '00000000-0000-4000-8000-000000000001', name: 'Heart Research', state: 'active' as const, row_version: 1 }
const gone = '00000000-0000-4000-8000-000000000009'
const field = (props: Partial<Parameters<typeof OwnJournalField>[0]>) => renderToStaticMarkup(<OwnJournalField journals={{ loading: false, data: [heart] }} label="For your journal" none="All journals" value={undefined} change={() => {}} {...props} />)

describe('the company\'s own journals', () => {
  it('offers each journal, and nothing before one is added', () => {
    expect(field({ value: heart.id })).toContain(`<option value="${heart.id}" selected="">Heart Research</option>`)
    expect(field({ journals: { loading: false, data: [] } })).toBe('')
    expect(field({ journals: { loading: true } })).toBe('')
  })
  it('says when the list failed, and keeps a choice that is no longer listed', () => {
    expect(field({ journals: { loading: false, error: 'x' } })).toContain('could not be loaded')
    expect(field({ value: gone })).toContain('Archived journal 00000000')
  })
  it('names journals and files', () => {
    expect(journalName([heart], heart.id)).toBe('Heart Research')
    expect(journalName([heart], null)).toBe('No journal chosen')
    expect(journalSlug(' Révista: Heart & Brain/2026 ')).toBe('revista-heart-brain-2026')
    expect(journalSlug('心臓')).toBe('')
    expect(journalSlug('a'.repeat(39) + ' b')).toBe('a'.repeat(39))
  })
  it('carries the journal from Contacts to the download', () => {
    const selection = { journal: heart.id, job: '', state: 'accepted', query: '', target: 'all' }
    expect(acceptedSelection(selection)).toMatchObject({ journal: heart.id })
    const options = selectionExport(selection)!
    expect(options.journal_id).toBe(heart.id)
    expect(selectionSummary(options)).toContain('one journal')
    expect(selectionExport({ ...selection, journal: 'partial' })).toBeUndefined()
    expect(selectionExport({ ...selection, journal: undefined })).not.toHaveProperty('journal_id')
  })
})
