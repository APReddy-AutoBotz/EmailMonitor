import type { ArticleOutcomePresence } from './models'

/** Input guidance only; the server remains authoritative for identity and access. */
export function isSupportedPaperDoi(value: string): boolean {
  const match = /^10\.[0-9]{4,9}\/[A-Za-z0-9._;()/:-]+$/.exec(value)
  return value.length <= 256 && match?.[0] === value && value.split('/').every(part => part !== '' && part !== '.' && part !== '..')
}

export function articleSelectionParams(job?: string | null, item?: string, presence: ArticleOutcomePresence = 'all', paper?: string) {
  return { ...(paper ? { paper_doi: paper } : {}), ...(job ? { job_id: job } : {}), ...(job && item ? { item_id: item } : {}), ...(presence !== 'all' ? { article_outcome_presence: presence } : {}) }
}

export function ArticlePresenceFilter({ value, change, disabled = false }: { value: ArticleOutcomePresence; change: (value: ArticleOutcomePresence) => void; disabled?: boolean }) {
  return <label>Articles to show<select value={value} disabled={disabled} onChange={event => change(event.target.value as ArticleOutcomePresence)}>
    <option value="all">All articles</option>
    <option value="observed_candidate">An address was found</option>
    <option value="completed_without_candidate">Read, no address in it</option>
    <option value="unresolved">Not certain</option>
  </select></label>
}

export function ArticlePresenceHelp() {
  return (
    <details className="governance-disclosure">
      <summary>
        <span className="disclosure-title">About this choice</span>
        <span className="disclosure-badge">Help</span>
      </summary>
      <div className="field-hint">
        <p>This changes the list of articles only, not the contacts. “An address was found” also counts addresses that turned out wrong or were rejected. “Read, no address in it” counts only articles we could read completely. Everything else is “Not certain”.</p>
      </div>
    </details>
  )
}
