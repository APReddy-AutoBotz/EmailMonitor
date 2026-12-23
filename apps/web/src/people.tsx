import { useState } from 'react'
import { Empty, Load, uid, useResource, type Context } from './ui'

// Document 117: a company gives its own people names. The names are for showing only;
// every rule and record still goes by the account ID.
export type Person = { identity_id: string; role: string; status: string; name: string | null; name_revision: number }

export function usePeople(c: Context, wanted = true) {
  return useResource<Person[]>(c.scope, wanted ? '/people' : null, c.revision)
}
/** The name of a person, or words that say plainly that there is none. The list can still be loading. */
export function personLabel(people: Person[] | undefined, id: string, me?: string) {
  const name = people?.find(person => person.identity_id === id)?.name
  if (id === me) return name ? `${name} (you)` : 'You'
  return name ?? (people ? 'Someone without a name' : 'Name not loaded')
}
const joiners = /[\u200c\u200d]/g, invisible = /[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u
/** The change request, cleaned as the server cleans it. An empty name takes the name away. */
export function nameChange(value: string, revision: number) {
  const name = value.trim()
  if ([...name].length > 80) throw new Error('A name can have at most 80 characters.')
  if (invisible.test(name.replace(joiners, ''))) throw new Error('The name has characters that cannot be shown. Type it again.')
  return { expected_revision: revision, name: name || null }
}

function PersonRow({ c, person }: { c: Context; person: Person }) {
  const [value, setValue] = useState(person.name ?? ''), [problem, setProblem] = useState('')
  const mine = person.identity_id === c.identity, editable = mine || c.can('membership.manage')
  const label = `Name of ${mine ? 'you' : person.name ?? 'account ' + person.identity_id}`
  return <tr>
    <td>{editable ? <form className="actions" aria-label={label} onSubmit={event => { event.preventDefault(); setProblem(''); try { const body = nameChange(value, person.name_revision); void c.act('Save name', () => c.scope.write(`/people/${uid(person.identity_id)}/name`, body), body.name ? 'Name saved.' : 'Name taken away.') } catch (error) { setProblem(error instanceof Error ? error.message : String(error)) } }}>
      <input aria-label={label} value={value} onChange={event => setValue(event.target.value)} /><button type="submit" disabled={value.trim() === (person.name ?? '')}>Save</button>
    </form> : person.name ?? 'No name yet'}{mine && <small>This is you</small>}{problem && <p role="alert" className="error">{problem}</p>}</td>
    <td>{person.role.replaceAll('_', ' ')}{person.status !== 'active' && <> (left)</>}</td>
    <td><small>{person.identity_id}</small></td>
  </tr>
}
export function PeopleTable({ c, people }: { c: Context; people: Person[] }) {
  return <div className="tablewrap" tabIndex={0}><table><caption>Names of your people</caption><thead><tr><th>Name</th><th>Role</th><th>Account ID</th></tr></thead><tbody>{people.map(person => <PersonRow key={person.identity_id + person.name_revision} c={c} person={person} />)}</tbody></table></div>
}
export function PeopleNames({ context: c }: { context: Context }) {
  const [open, setOpen] = useState(false)
  const people = usePeople(c, open)
  return <section className="people-names" aria-labelledby="people-names-title"><h4 id="people-names-title">Names of your people</h4>
    <p>A name shows who sent an email, who has a reply and who changed something. Everyone in your organization can see the names. {c.can('membership.manage') ? 'You can name everyone. Leave a name empty to take it away.' : 'You can change your own name. An owner or admin can change the others.'}</p>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Close names' : 'Show names'}</button>
    {open && <Load resource={people}>{data => data.length ? <PeopleTable c={c} people={data} /> : <Empty>No people yet.</Empty>}</Load>}
  </section>
}
