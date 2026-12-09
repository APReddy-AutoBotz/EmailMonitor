import { useState } from 'react'
import { Empty, Load, Time, uid, useResource, type Context } from './ui'

export type SavedSearch = {
  id: string; organization_id: string; name: string; request: Record<string, unknown>
  schedule: 'none' | 'daily' | 'weekly'; state: 'active' | 'archived'
  created_at: string; last_run_at: string | null; last_job_id: string | null; next_run_at: string | null; row_version: number
}
const schedules = { none: 'Not scheduled', daily: 'Daily', weekly: 'Weekly' } as const

export function saveSearch(c: Context, name: string, schedule: SavedSearch['schedule'], request: (() => Record<string, unknown>) | undefined) {
  const trimmed = name.trim()
  if (!request) throw new Error('Only keyword searches can be saved.')
  if (!trimmed || trimmed.length > 100) throw new Error('Enter a name of 1 to 100 characters.')
  const body = request()
  return c.act('Save search', () => c.scope.write('/saved-searches', { name: trimmed, request: body, schedule }), 'Search saved. Run it from Show saved searches.')
}
export function runSearch(c: Context, row: SavedSearch) {
  return c.act('Run saved search', async () => {
    const result = await c.scope.write<{ job_id: string; since: string | null }>(`/saved-searches/${uid(row.id)}/run`, undefined)
    if (!c.scope.closed) c.openJob(result.job_id)
  }, 'Draft job created from the saved search. Plan and launch it as usual.')
}

export function SavedSearches({ context: c, current }: { context: Context; current?: () => Record<string, unknown> }) {
  // The list loads only when asked for, so the New extraction form makes no extra request.
  const [open, setOpen] = useState(false)
  const rows = useResource<SavedSearch[]>(c.scope, open ? '/saved-searches' : null, c.revision)
  const [name, setName] = useState(''), [schedule, setSchedule] = useState<SavedSearch['schedule']>('none'), [problem, setProblem] = useState('')
  const writer = c.can('source.acquire')
  const guarded = (work: () => unknown) => { setProblem(''); try { void work() } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }
  return <section className="saved-searches" aria-labelledby="saved-searches-title"><h4 id="saved-searches-title">Saved searches</h4>
    <p>Save the keyword search above to run it again later. After the first run, a repeat asks only for articles published since the previous run. A schedule records when the next run is due; runs are started here, and each still needs its plan and launch.</p>
    {problem && <p role="alert" className="error">{problem}</p>}
    {writer && <div role="group" aria-label="Save this search"><label>Name<input value={name} maxLength={100} onChange={event => setName(event.target.value)} /></label><label>Schedule<select value={schedule} onChange={event => setSchedule(event.target.value as SavedSearch['schedule'])}>{Object.entries(schedules).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><button type="button" disabled={!current} onClick={() => guarded(() => saveSearch(c, name, schedule, current))}>Save this search</button></div>}
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Hide saved searches' : 'Show saved searches'}</button>
    {open && <Load resource={rows}>{data => data.length ? <table><caption>Saved searches for this organization</caption><thead><tr><th>Name</th><th>Schedule</th><th>Last run</th><th>Next run due</th><th>Action</th></tr></thead><tbody>{data.map(row => <tr key={row.id}>
      <td>{row.name}</td>
      <td>{writer ? <select aria-label={`Schedule for ${row.name}`} value={row.schedule} onChange={event => void c.act('Change schedule', () => c.scope.write(`/saved-searches/${uid(row.id)}/schedule`, { schedule: event.target.value, expected_revision: row.row_version }))}>{Object.entries(schedules).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select> : schedules[row.schedule]}</td>
      <td>{row.last_run_at ? <Time value={row.last_run_at} zone={c.zone} /> : 'Never'}</td>
      <td>{row.next_run_at ? <Time value={row.next_run_at} zone={c.zone} /> : '—'}</td>
      <td>{writer && <><button type="button" onClick={() => void runSearch(c, row)}>Run now</button><button type="button" className="danger" onClick={() => c.confirm('Archive saved search', `Archive "${row.name}". It will no longer be listed or run; jobs it created stay.`, () => c.scope.write(`/saved-searches/${uid(row.id)}/archive`, { expected_revision: row.row_version }))}>Archive</button></>}</td>
    </tr>)}</tbody></table> : <Empty>No saved searches yet.</Empty>}</Load>}
  </section>
}
