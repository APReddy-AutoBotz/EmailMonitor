import type { ResourceUsage } from './models'
import { useResource, type Context } from './ui'

// WP-7.2: warn every member when the organization nears or reaches its monthly
// article-resolution allowance. The database refuses a new unit once reserved and
// settled units reach the allowance (ENTITLEMENT_BUDGET_EXHAUSTED); this only shows it.
export const NEAR_SHARE = 0.8
export type UsageLevel = 'ok' | 'near' | 'exhausted' | 'none'
type Counts = Pick<ResourceUsage, 'settled_resolution_units' | 'reserved_resolution_units' | 'monthly_unit_limit' | 'period_start'>

export function usageLevel(usage: Counts): UsageLevel {
  const used = usage.settled_resolution_units + usage.reserved_resolution_units
  if (usage.monthly_unit_limit <= 0) return 'none'
  if (used >= usage.monthly_unit_limit) return 'exhausted'
  if (used >= usage.monthly_unit_limit * NEAR_SHARE) return 'near'
  return 'ok'
}
/** The first day of the next UTC month after the period's start, as YYYY-MM-DD. */
export function nextReset(periodStart: string): string {
  const match = /^(\d{4})-(\d{2})-\d{2}/.exec(periodStart)
  if (!match) return 'the start of next month'
  const next = new Date(Date.UTC(Number(match[1]), Number(match[2]), 1))
  return next.toISOString().slice(0, 10)
}
export function UsageAlertBanner({ usage }: { usage: Counts }) {
  const level = usageLevel(usage)
  if (level === 'ok') return null
  const used = usage.settled_resolution_units + usage.reserved_resolution_units
  const limit = usage.monthly_unit_limit
  const reset = nextReset(usage.period_start)
  if (level === 'none') return <p role="alert" className="error">This organization may not read any articles, because its monthly limit is 0. An owner can change the limit in Settings.</p>
  if (level === 'exhausted') return <p role="alert" className="error">Your organization reached its limit of articles for this month ({used.toLocaleString('en-US')} of {limit.toLocaleString('en-US')} articles). No new articles are read until {reset} (UTC), or until an owner raises the limit in Settings.</p>
  return <p role="status" className="warning">{Math.floor((used / limit) * 100)}% of the articles for this month are used ({used.toLocaleString('en-US')} of {limit.toLocaleString('en-US')} articles). The count starts again on {reset} (UTC).</p>
}
/** Loads the current month's counts; shows nothing while loading, on an error, or below 80%. */
export function UsageAlert({ context: c }: { context: Context }) {
  const usage = useResource<ResourceUsage>(c.scope, '/resource-usage', c.revision)
  return usage.data ? <UsageAlertBanner usage={usage.data} /> : null
}
