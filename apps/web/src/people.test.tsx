import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { nameChange, PeopleNames, PeopleTable, personLabel, type Person } from './people'
import type { Context } from './ui'
import { LastEmail } from './views'

const me = '00000000-0000-4000-8000-0000000000aa', other = '00000000-0000-4000-8000-0000000000bb'
const people: Person[] = [
  { identity_id: me, role: 'operator', status: 'active', name: 'Sample Editor', name_revision: 2 },
  { identity_id: other, role: 'data_steward', status: 'revoked', name: null, name_revision: 0 },
]
function context(capabilities: string[]): Context {
  return { scope: new ApiScope('00000000-0000-4000-8000-000000000001', 'synthetic-only'), can: cap => capabilities.includes(cap), confirm: vi.fn(), act: vi.fn(), refresh: vi.fn(), identity: me, zone: 'UTC', revision: 0, openJob: vi.fn() }
}
describe('names of people', () => {
  it('shows a name, and never an invented one', () => {
    expect(personLabel(people, me)).toBe('Sample Editor'); expect(personLabel(people, me, me)).toBe('Sample Editor (you)')
    expect(personLabel(people, other)).toBe('Someone without a name'); expect(personLabel(undefined, me, me)).toBe('You'); expect(personLabel(undefined, other)).toBe('Name not loaded')
  })
  it('cleans the name as the server does', () => {
    expect(nameChange('  Sample Editor ', 2)).toEqual({ expected_revision: 2, name: 'Sample Editor' })
    expect(nameChange('  ', 2)).toEqual({ expected_revision: 2, name: null })
    expect(nameChange('\u0915\u094d\u200d\u0937', 0).name).toBe('\u0915\u094d\u200d\u0937')
    expect(() => nameChange('a'.repeat(81), 0)).toThrow('80'); expect(() => nameChange('A\u202eB', 0)).toThrow('cannot be shown')
  })
  it('lets people change only their own name unless they manage people', () => {
    const own = renderToStaticMarkup(<PeopleTable c={context([])} people={people} />)
    expect(own.match(/<form/g)).toHaveLength(1); expect(own).toContain('No name yet'); expect(own).toContain('data steward (left)')
    expect(renderToStaticMarkup(<PeopleTable c={context(['membership.manage'])} people={people} />).match(/<form/g)).toHaveLength(2)
  })
  it('says who emailed a contact last, and leaves the name out when it was not recorded', () => {
    const row = { batch_id: 'b', association_id: 'a', sent_at: '2026-12-20T09:00:00Z', campaign: 'Vaccine authors', journal: 'Demo Journal', sent_by: other, sent_by_name: 'Sample Colleague' }
    const html = renderToStaticMarkup(<LastEmail row={row} zone="UTC" />)
    expect(html).toContain('for Demo Journal by Sample Colleague'); expect(html).toContain('Vaccine authors')
    expect(renderToStaticMarkup(<LastEmail row={{ ...row, sent_by: null, sent_by_name: null }} zone="UTC" />)).toContain('for Demo Journal (campaign')
    expect(renderToStaticMarkup(<LastEmail row={undefined} zone="UTC" />)).toBe('')
  })
  it('loads the names only when opened', () => {
    const c = context([]), request = vi.spyOn(c.scope, 'request')
    expect(renderToStaticMarkup(<PeopleNames context={c} />)).toContain('Show names'); expect(request).not.toHaveBeenCalled()
  })
})
