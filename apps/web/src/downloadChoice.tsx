import { useState } from 'react'
import type { ExportOptions } from './models'

export type DownloadChoice = 'everything' | 'new' | 'today' | 'dates'
type Range = Pick<ExportOptions, 'found_from' | 'found_to' | 'new_contacts_only'>

/** The calendar day (YYYY-MM-DD) at a moment in the organization's time zone. */
export function dayIn(moment: Date, zone: string): string {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', { timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(moment).map(part => [part.type, part.value]))
  return `${parts.year}-${parts.month}-${parts.day}`
}
export function nextDay(day: string): string {
  const date = new Date(day + 'T00:00:00Z')
  date.setUTCDate(date.getUTCDate() + 1)
  return date.toISOString().slice(0, 10)
}
function offsetAt(moment: number, zone: string): number {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-CA', { timeZone: zone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit' }).formatToParts(new Date(moment)).map(part => [part.type, Number(part.value)]))
  return Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second) - moment
}
/** The instant a calendar day starts in a time zone, also on days the clocks change. */
export function dayStart(day: string, zone: string): string {
  if (!/^20\d\d-\d\d-\d\d$/.test(day) || Number.isNaN(Date.parse(day + 'T00:00:00Z'))) throw new Error('Calendar day required')
  const wall = Date.parse(day + 'T00:00:00Z')
  const first = wall - offsetAt(wall, zone)
  return new Date(wall - offsetAt(first, zone)).toISOString()
}
/** Undefined while the chosen dates are incomplete or the wrong way round. */
export function choiceOptions(choice: DownloadChoice, zone: string, from = '', to = '', now = new Date()): Range | undefined {
  const none: Range = { new_contacts_only: undefined, found_from: undefined, found_to: undefined }
  if (choice === 'everything') return none
  if (choice === 'new') return { ...none, new_contacts_only: true }
  if (choice === 'today') return { ...none, found_from: dayStart(dayIn(now, zone), zone) }
  if (!from || !to || from > to) return undefined
  try { return { ...none, found_from: dayStart(from, zone), found_to: dayStart(nextDay(to), zone) } } catch { return undefined }
}
export function DownloadChoiceField({ zone, change }: { zone: string; change: (patch: Partial<ExportOptions> | undefined) => void }) {
  const [choice, setChoice] = useState<DownloadChoice>('everything'), [from, setFrom] = useState(''), [to, setTo] = useState('')
  const apply = (next: DownloadChoice, start: string, end: string) => {
    setChoice(next); setFrom(start); setTo(end)
    const range = choiceOptions(next, zone, start, end)
    // The article list covers every article, whatever the contact choice, so it starts off.
    change(range && { ...range, ...(next === 'everything' ? {} : { include_article_outcomes: false }) })
  }
  return <div className="field"><label>Which contacts<select value={choice} onChange={event => apply(event.target.value as DownloadChoice, from, to)}>
    <option value="everything">Everything</option><option value="new">Only new contacts (not in an earlier file)</option><option value="today">Found today</option><option value="dates">Choose dates</option>
  </select></label>
    {choice === 'dates' && <><label>Found from<input type="date" required value={from} onChange={event => apply('dates', event.target.value, to)} /></label><label>Found up to and including<input type="date" required min={from} value={to} onChange={event => apply('dates', from, event.target.value)} /></label></>}
    {choice === 'new' && <p>A contact counts as new until it is in a file for any of your journals, even if nobody downloaded that file. Files are kept for up to 24 hours, so save each one. To get contacts from a lost file again, choose dates.</p>}
    {(choice === 'today' || choice === 'dates') && <p>Days follow your organization's time zone ({zone}).</p>}
  </div>
}
