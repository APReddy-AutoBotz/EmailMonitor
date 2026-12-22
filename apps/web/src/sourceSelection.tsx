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
  return <label>Retained source<select value={value ?? ''} onChange={event => { if (validSourceSelection(event.target.value)) change((event.target.value || undefined) as RetainedSource | undefined) }}>
    <option value="">All currently authorized sources</option><option value={syntheticSource}>Synthetic Publisher · registered provenance</option><option value={europePmcSource}>Europe PMC · fixture Open Access</option><option value={europePmcLiveSource}>Europe PMC · live Open Access</option>
  </select></label>
}
const liveSource = (source: Source | undefined) =>
  source?.source_id === europePmcLiveSource && source.enabled === true && source.execution_mode === 'live'
export function sourceState(source: Source): string {
  if (source.enabled === false) return 'Temporarily unavailable'
  if (liveSource(source)) return 'Live source; your organization needs owner approval and an approved live policy'
  if (source.enabled !== true || source.execution_mode !== 'fixture') return 'Availability unverified'
  return source.source_id === syntheticSource ? 'Registered fixture source; server planning required' : 'Unsupported by this fixture workflow'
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
  return <dl><div><dt>Registered source</dt><dd>{source.source_id}</dd></div>
    <div><dt>Availability</dt><dd>{sourceState(source)}</dd></div>
    <div><dt>Access mode</dt><dd>{source.execution_mode === 'fixture' ? 'Authored fixtures only; no live acquisition' : liveSource(source) ? 'Live: www.ebi.ac.uk, plus the PMC Cloud Service (NLM) for articles when your approved policy names it, through the egress proxy, one request at a time; open-access full text only' : 'Unverified'}</dd></div>
    <div><dt>Health</dt><dd>Unknown; no live certification or canary is implied</dd></div>
    <div><dt>Capabilities</dt><dd>{source.source_id === syntheticSource ? 'Registered keyword and article inputs; HTML, controlled XML, tooltip and local PDF routes each require their existing policy and worker composition.' : liveSource(source) ? 'Keyword input only. Contacts found stay "needs review" until a person accepts them.' : 'Unsupported by this fixture workflow'}</dd></div>
    <div><dt>Limitations</dt><dd>Publication-date, journal and article-type filters are unavailable. A route or parser is not a separate registered source.</dd></div></dl>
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
