import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { campaignsToApprove, contactsToCheck, repliesWaiting } from './home'
import { MainMenu, menu, menuGroup, PageTabs, screens, screenText } from './navigation'
import type { Campaign } from './campaigns'
import type { Contact } from './models'
import type { Item } from './replies'

const buttons = (html: string) => [...html.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map(match => match[1])

describe('main menu', () => {
  it('has six entries and still reaches every screen exactly once', () => {
    expect(buttons(renderToStaticMarkup(<MainMenu screen="Dashboard" open={vi.fn()} />))).toEqual(['Home', 'Find authors', 'Contacts', 'Email', 'Replies', 'Settings'])
    expect(menu.flatMap(group => group.screens).sort()).toEqual([...screens].sort())
  })
  it('never gives a page tab the name of a menu entry or of another tab', () => {
    const tabs = menu.filter(group => group.screens.length > 1).flatMap(group => group.screens.map(screen => screenText[screen].title))
    expect(new Set([...tabs, ...menu.map(group => group.label)]).size).toBe(tabs.length + menu.length)
  })
  it.each(screens)('marks where %s is', screen => {
    const main = renderToStaticMarkup(<MainMenu screen={screen} open={vi.fn()} />), tabs = renderToStaticMarkup(<PageTabs screen={screen} open={vi.fn()} />)
    expect(main.match(/aria-current/g)).toHaveLength(1)
    expect(main).toMatch(new RegExp(`aria-current="(page|true)">${menuGroup(screen).label}<`))
    if (menuGroup(screen).screens.length === 1) expect(tabs).toBe('')
    else expect(tabs).toContain(`aria-current="page">${screenText[screen].title}<`)
  })
})
describe('what is waiting on Home', () => {
  it('says how many replies wait, how long, and when the list is cut off', () => {
    const item = (age_seconds: number) => ({ age_seconds }) as Item
    expect(repliesWaiting([])).toBeNull()
    expect(repliesWaiting([item(7200)])?.title).toBe('1 reply needs an answer')
    expect(repliesWaiting([item(60), item(259200)])).toEqual({ title: '2 replies need an answer', detail: 'The oldest has waited 3 days.' })
    expect(repliesWaiting(Array.from({ length: 100 }, () => item(60)))?.title).toBe('At least 100 replies need an answer')
  })
  it('never states an exact number of contacts when there are more pages', () => {
    const items = [{}, {}] as Contact[]
    expect(contactsToCheck({ items: [], next_cursor: null })).toBeNull()
    expect(contactsToCheck({ items, next_cursor: null })?.title).toBe('2 contacts need checking')
    expect(contactsToCheck({ items, next_cursor: 'x' })?.title).toBe('More than 2 contacts need checking')
  })
  it('counts only campaigns nobody approved yet', () => {
    const row = (state: Campaign['state']) => ({ state }) as Campaign
    expect(campaignsToApprove([row('approved'), row('completed'), row('cancelled')])).toBeNull()
    expect(campaignsToApprove([row('draft'), row('paused')])?.title).toBe('1 email campaign needs approval')
  })
})
