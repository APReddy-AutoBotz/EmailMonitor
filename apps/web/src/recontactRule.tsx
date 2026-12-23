import { useState } from 'react'
import { Load, useResource, type Context } from './ui'

// Document 116: after any campaign of the company emailed a person, every campaign
// skips that person for a number of days. The server enforces it; 0 switches it off.
export type RecontactRule = { days: number; revision: number }

/** The change request. Only a whole number of days is accepted; nothing is assumed. */
export function recontactChange(value: string, revision: number) {
  const typed = value.trim(), days = Number(typed)
  if (!/^\d{1,3}$/.test(typed) || days > 365) throw new Error('Enter a whole number of days from 0 to 365.')
  return { expected_revision: revision, days }
}
export function recontactStatus(days: number) {
  if (days === 0) return 'Switched off: two of your journals can email the same person on the same day.'
  return `After a campaign emailed a person, no campaign of your company emails that person again for ${days} ${days === 1 ? 'day' : 'days'}.`
}

function Editor({ c, rule }: { c: Context; rule: RecontactRule }) {
  const [value, setValue] = useState(String(rule.days)), [problem, setProblem] = useState('')
  return <form aria-label="Days before writing again" onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = recontactChange(value, rule.revision); void c.act('Save days before writing again', () => c.scope.write('/recontact-rule', body), 'Number of days saved.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
    {problem && <p role="alert" className="error">{problem}</p>}
    <label>Days to wait (0 switches it off)<input type="number" min={0} max={365} value={value} onChange={event => setValue(event.target.value)} /></label>
    <button type="submit">Save days</button>
  </form>
}

export function RecontactSetting({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false)
  const rule = useResource<RecontactRule>(c.scope, open ? '/recontact-rule' : null, c.revision)
  return <section className="recontact-rule" aria-labelledby="recontact-title"><h4 id="recontact-title">Writing to the same person again</h4>
    <p>This stops two of your journals from emailing the same author soon after each other. Your own test addresses are not limited. A person marked “Do not contact” is never emailed, whatever you choose here.</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close days to wait' : 'Show days to wait'}</button>
    {open && <Load resource={rule}>{data => <>
      <p role="status">{recontactStatus(data.days)}</p>
      {c.can('mailbox.manage') ? <Editor key={data.revision} c={c} rule={data} /> : <p>Only an owner or admin can change this.</p>}
    </>}</Load>}
  </section>
}
