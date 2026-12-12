import { useState } from 'react'
import { ApiError } from './client'
import { Load, useResource, type Context } from './ui'

// WP-7.2: the monthly usage statement (migration 0047) for owners, admins and managers
// (document 109). Counts only, no content; prices, invoices and payment are not built.
export type UsageStatement = {
  organization_id: string; month: string; find_jobs_created: number; resolution_units_settled: number; emails_sent: number
  digests_sent: number; inbound_messages: number; external_decisions: number; decision_input_tokens: number
  decision_provider_cost: number; active_mailboxes: number; active_members: number; billing_implemented: boolean
}
type Measure = Exclude<keyof UsageStatement, 'organization_id' | 'month' | 'billing_implemented'>
export const measures: [Measure, string][] = [
  ['find_jobs_created', 'Find jobs created'],
  ['resolution_units_settled', 'Article resolution units settled'],
  ['emails_sent', 'Emails sent (campaigns)'],
  ['digests_sent', 'Manager digests sent'],
  ['inbound_messages', 'Inbound messages stored'],
  ['external_decisions', 'External reply decisions'],
  ['decision_input_tokens', 'Decision provider input tokens'],
  ['decision_provider_cost', 'Decision provider cost (provider credits)'],
  ['active_mailboxes', 'Active mailboxes (now)'],
  ['active_members', 'Active members (now)'],
]
const monthPattern = /^(20[2-9]\d)-(0[1-9]|1[0-2])$/

/** The last `count` calendar months in UTC, newest first, as YYYY-MM. */
export function recentMonths(now: Date, count = 12): string[] {
  const months: string[] = []
  for (let back = 0; back < count; back++) {
    const at = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - back, 1))
    months.push(`${at.getUTCFullYear()}-${String(at.getUTCMonth() + 1).padStart(2, '0')}`)
  }
  return months
}
export function statementPath(month: string, file = false): string {
  if (!monthPattern.test(month)) throw new Error('Choose a month as YYYY-MM.')
  return `/usage-statement${file ? '.csv' : ''}?month=${month}`
}
export function formatMeasure(key: Measure, value: number): string {
  return key === 'decision_provider_cost' ? value.toFixed(4) : value.toLocaleString('en-US')
}

async function download(c: Context, month: string) {
  const response = await c.scope.response(statementPath(month, true))
  if (!(response.headers.get('content-type') ?? '').startsWith('text/csv')) throw new ApiError(0, 'Unexpected file format.')
  const object = URL.createObjectURL(await response.blob())
  try { const link = document.createElement('a'); link.href = object; link.download = `usage-${month}.csv`; link.click() }
  finally { setTimeout(() => URL.revokeObjectURL(object), 1000) }
}

export function StatementTable({ statement }: { statement: UsageStatement }) {
  return <table><caption>Usage in {statement.month} (UTC calendar month)</caption><thead><tr><th>Measure</th><th>Value</th></tr></thead>
    <tbody>{measures.map(([key, label]) => <tr key={key}><td>{label}</td><td>{formatMeasure(key, statement[key])}</td></tr>)}</tbody></table>
}

export function UsageStatementPanel({ context: c, now = new Date() }: { context: Context; now?: Date }) {
  const months = recentMonths(now)
  const [month, setMonth] = useState(months[0])
  const allowed = c.can('billing.read')
  const statement = useResource<UsageStatement>(c.scope, allowed ? statementPath(month) : null, c.revision)
  if (!allowed) return null
  return <section className="usage-statement" aria-labelledby="usage-statement-title"><h4 id="usage-statement-title">Monthly usage statement</h4>
    <p>Counts of the work done in this organization in one calendar month (UTC). It shows no message or contact content. Prices, invoices and payment are not part of this application yet.</p>
    <label>Month<select value={month} onChange={event => setMonth(event.target.value)}>{months.map(value => <option key={value} value={value}>{value}</option>)}</select></label>
    <Load resource={statement}>{data => <><StatementTable statement={data} /><button type="button" onClick={() => void c.act('Download usage statement', () => download(c, data.month))}>Download CSV</button></>}</Load>
  </section>
}
