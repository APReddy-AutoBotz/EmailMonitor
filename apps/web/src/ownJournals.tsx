import type { Journal } from './mailboxes'
import { useResource, type Context, type Resource } from './ui'

/** The company's own journals (document 112), not the journals that published the articles. */
export function useOwnJournals(c: Context, needed = true): Resource<Journal[]> {
  return useResource<Journal[]>(c.scope, needed ? '/journals' : null, c.revision)
}
export function journalName(journals: Journal[] | undefined, id: string | null | undefined): string {
  if (!id) return 'No journal chosen'
  return journals?.find(value => value.id === id)?.name ?? 'Archived journal ' + id.slice(0, 8)
}
/** Part of a download's file name: letters and digits only, so every system accepts it. */
export function journalSlug(name: string): string {
  return name.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40).replace(/-+$/, '')
}
/** Nothing is shown to an organization that has not added a journal yet. */
export function OwnJournalField({ journals, label, none, value, change }: { journals: Resource<Journal[]>; label: string; none: string; value: string | undefined; change: (id: string | undefined) => void }) {
  if (journals.error) return <p role="alert" className="error">Your journals could not be loaded. Refresh before choosing one.</p>
  if (!value && !journals.data?.length) return null
  const known = journals.data?.some(journal => journal.id === value)
  return <label>{label}<select value={value ?? ''} onChange={event => change(event.target.value || undefined)}><option value="">{none}</option>{value && !known && <option value={value}>{journalName(journals.data, value)}</option>}{journals.data?.map(journal => <option key={journal.id} value={journal.id}>{journal.name}</option>)}</select></label>
}
