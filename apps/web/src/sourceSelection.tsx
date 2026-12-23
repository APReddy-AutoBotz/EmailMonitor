import type { ResultSource, Source } from './models'

export const syntheticSource = 'synthetic-publisher' as const
// Fixture-only Europe PMC catalog source (OA-030): its rows are selected only by name.
export const europePmcSource = 'europe-pmc' as const
// Live Europe PMC (WP-1.5d-8): the owner-approved live source. Selecting it only asks
// the server to plan; the server and SQL decide whether this tenant may run it.
export const europePmcLiveSource = 'europe-pmc-live' as const
export type RetainedSource = ResultSource
const retainedSources: readonly string[] = [syntheticSource, europePmcSource, europePmcLiveSource]
export const validSourceSelection = (value?: string) => value === undefined || value === '' || retainedSources.includes(value)
export function SourceFilter({ value, change }: { value?: string; change: (value: RetainedSource | undefined) => void }) {
  return <label>Found in<select value={value ?? ''} onChange={event => { if (validSourceSelection(event.target.value)) change((event.target.value || undefined) as RetainedSource | undefined) }}>
    <option value="">All sources</option><option value={syntheticSource}>Synthetic Publisher · registered provenance</option><option value={europePmcSource}>Europe PMC · fixture Open Access</option><option value={europePmcLiveSource}>Europe PMC · live Open Access</option>
  </select></label>
}
const liveSource = (source: Source | undefined) =>
  source?.source_id === europePmcLiveSource && source.enabled === true && source.execution_mode === 'live'
export function sourceState(source: Source): string {
  if (source.enabled === false) return 'Temporarily unavailable'
  if (liveSource(source)) return 'Reads the live website, once an owner or data steward of your organization has approved it'
  if (source.enabled !== true || source.execution_mode !== 'fixture') return 'Not known'
  return source.source_id === syntheticSource ? 'Sample pages; each search is checked before it starts' : 'Cannot be used in this version'
}
export function sourceSelectable(source: Source | undefined): boolean {
  return (source?.source_id === syntheticSource && source.enabled === true && source.execution_mode === 'fixture')
    || liveSource(source)
}
export function sourceLabel(source: Source): string {
  if (source.source_id === syntheticSource) return 'Synthetic Publisher · authored fixtures'
  if (source.source_id === europePmcLiveSource) return 'Europe PMC · live Open Access'
  return source.source_id
}
export function SourceFacts({ source }: { source: Source }) {
  return <dl><div><dt>Source ID</dt><dd>{source.source_id}</dd></div>
    <div><dt>Can it be used?</dt><dd>{sourceState(source)}</dd></div>
    <div><dt>What it reads</dt><dd>{source.execution_mode === 'fixture' ? 'Made-up sample pages only, never a live website' : liveSource(source) ? 'Open access articles from Europe PMC (www.ebi.ac.uk), and from the PubMed Central download service if your approval names it. One request at a time.' : 'Not known'}</dd></div>
    <div><dt>Is it working now?</dt><dd>Not known. We do not test it all the time.</dd></div>
    <div><dt>How you can search</dt><dd>{source.source_id === syntheticSource ? 'By topic or by a link to an article. What it may read depends on the rules approved below.' : liveSource(source) ? 'By topic only. A person must confirm each contact it finds.' : 'Not in this version'}</dd></div>
    <div><dt>Not possible yet</dt><dd>Choosing by publication date, journal or kind of article.</dd></div></dl>
}

// Returning to the same inputs must not revive a response from an earlier request.
export class PlanInputGeneration {
  private signature?: string
  private generation = 0
  observe(signature: string): number {
    if (signature !== this.signature) { this.signature = signature; this.generation += 1 }
    return this.generation
  }
  // A new request supersedes an older response even when its inputs are unchanged.
  begin(): number { this.generation += 1; return this.generation }
  current(value: number): boolean { return value === this.generation }
}
