import type { Campaign } from './campaigns'
import type { Contact, Job, Page } from './models'
import type { Screen } from './navigation'
import { duration, type Item } from './replies'
import { Empty, Load, useResource, type Context, type Resource } from './ui'
import { JobTable } from './views'

type Go = (screen: Screen) => void
/** One line under "Waiting for you". A failed check is said, never shown as "nothing waiting". */
function Waiting<T>({ resource, what, line }: { resource: Resource<T>; what: string; line: (data: T) => { title: string; detail: string; action: string; go: () => void } | null }) {
  if (resource.loading) return <li><p role="status">Checking {what}…</p></li>
  if (resource.error) return <li><p role="alert" className="error">We could not check {what}. Refresh this page to try again.</p></li>
  const value = resource.data === undefined ? null : line(resource.data)
  if (!value) return <li className="waiting-none">No {what} waiting.</li>
  return <li><div><strong>{value.title}</strong><span>{value.detail}</span></div><button onClick={value.go}>{value.action}</button></li>
}
const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
export function repliesWaiting(items: Item[], full = 100) {
  if (!items.length) return null
  const oldest = Math.max(...items.map(item => item.age_seconds))
  return { title: items.length >= full ? `At least ${full} replies need an answer` : count(items.length, 'reply needs an answer', 'replies need an answer'), detail: `The oldest has waited ${duration(oldest)}.` }
}
export function contactsToCheck(page: Page<Contact>) {
  if (!page.items.length) return null
  return { title: page.next_cursor ? `More than ${page.items.length} contacts need checking` : count(page.items.length, 'contact needs checking', 'contacts need checking'), detail: 'We found an address but are not sure whose it is.' }
}
export function campaignsToApprove(campaigns: Campaign[]) {
  const drafts = campaigns.filter(row => row.state === 'draft')
  if (!drafts.length) return null
  return { title: count(drafts.length, 'email campaign needs approval', 'email campaigns need approval'), detail: 'Nothing is sent before someone approves it.' }
}
const steps: { title: string; text: string; action: string; screen: Screen }[] = [
  { title: 'Find authors', text: 'Search by topic, or paste a link to an article.', action: 'Start a search', screen: 'New extraction' },
  { title: 'Check contacts', text: 'See each address and where it was published. Download them as Excel or CSV.', action: 'See contacts', screen: 'Contacts' },
  { title: 'Email them', text: 'Write one message and choose who gets it.', action: 'See campaigns', screen: 'Templates' },
  { title: 'Handle replies', text: 'See who answered and what they need.', action: 'See replies', screen: 'Inbox' },
]
export function Home({ context: c, navigate }: { context: Context; navigate: Go }) {
  const jobs = useResource<Job[]>(c.scope, '/jobs', c.revision)
  const replies = useResource<Item[]>(c.scope, '/attention?status=open', c.revision)
  const contacts = useResource<Page<Contact>>(c.scope, '/contacts?' + new URLSearchParams({ state: 'needs_review', author_target: 'all', query: '', limit: '25' }), c.revision)
  const campaigns = useResource<Campaign[]>(c.scope, '/campaigns', c.revision)
  return <><section aria-labelledby="waiting-title"><h4 id="waiting-title">Waiting for you</h4><ul className="waiting">
    <Waiting resource={replies} what="replies" line={data => { const value = repliesWaiting(data); return value && { ...value, action: 'Open replies', go: () => navigate('Inbox') } }} />
    <Waiting resource={contacts} what="contacts to check" line={data => { const value = contactsToCheck(data); return value && { ...value, action: 'Check contacts', go: () => navigate('Review queue') } }} />
    <Waiting resource={campaigns} what="campaigns" line={data => { const value = campaignsToApprove(data); return value && { ...value, action: 'Review campaigns', go: () => navigate('Templates') } }} /></ul></section>
    <section aria-labelledby="steps-title"><h4 id="steps-title">How it works</h4><ol className="steps">{steps.map((step, index) => <li key={step.title}><span className="step-num" aria-hidden="true">{index + 1}</span><strong>{step.title}</strong><p>{step.text}</p><button className={index === 0 ? 'primary' : undefined} onClick={() => navigate(step.screen)}>{step.action}</button></li>)}</ol></section>
    <section aria-labelledby="recent-title"><h4 id="recent-title">Recent searches</h4><Load resource={jobs}>{data => data.length ? <JobTable jobs={data.slice(0, 5)} context={c} caption="Your latest searches" /> : <Empty>No searches yet. Start one to find your first authors.</Empty>}</Load></section>
    <details><summary>What this demo can and cannot do</summary><p>It reads built-in sample pages from one made-up publisher. Sample XML articles and pages that need a browser are read only when someone approves that sample source separately and the matching worker is installed; the standard worker refuses them.</p><p>It cannot open live publisher websites, other DOI or provider links, or live PDFs. It does not read scanned text or search the wider web, and it refuses filters it cannot apply.</p><p>A confirmed contact means the article links this person to this address. It does not mean the mailbox still works, that the same person was matched across articles, or that you may email them.</p></details></>
}
