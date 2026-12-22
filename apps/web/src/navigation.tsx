export const screens = ['Dashboard', 'Open Access', 'New extraction', 'Jobs', 'Contacts', 'Review queue', 'Inbox', 'Exports', 'Templates', 'Sources', 'Usage', 'Audit', 'Settings'] as const
/** Internal screen ids. What people read is the title below. */
export type Screen = typeof screens[number]
export type ScreenText = { title: string; intro: string }
export type MenuGroup = { label: string; screens: readonly Screen[] }

export const screenText: Record<Screen, ScreenText> = {
  Dashboard: { title: 'Home', intro: 'Find the authors of research articles, email them, and keep up with their replies.' },
  'New extraction': { title: 'New search', intro: 'Read research articles and collect the email addresses their authors published. Addresses are never guessed.' },
  Jobs: { title: 'Searches', intro: 'Every search you started, and how far it is. You can leave this page; a running search keeps going.' },
  'Open Access': { title: 'Open access articles', intro: 'Find authors in free-to-read articles.' },
  Contacts: { title: 'All contacts', intro: 'Authors and the email addresses they published.' },
  'Review queue': { title: 'To check', intro: 'We found these addresses but are not sure whose they are. Read the proof, then confirm or reject.' },
  Exports: { title: 'Downloads', intro: 'Save your contacts as an Excel or CSV file.' },
  Templates: { title: 'Email', intro: 'Send one message to a group of contacts. Someone must approve it first.' },
  Inbox: { title: 'Replies', intro: 'Messages that need a person come first. Nothing written in a message is ever followed automatically.' },
  Settings: { title: 'Organization and mailboxes', intro: 'Set these up once. Owners and admins can change them.' },
  Sources: { title: 'Where we can search', intro: 'The websites and article databases this version knows, and whether your organization approved them.' },
  Usage: { title: 'Usage', intro: 'What your organization used this month.' },
  Audit: { title: 'Activity log', intro: 'Who did what, and when.' },
}
export const menu: readonly MenuGroup[] = [
  { label: 'Home', screens: ['Dashboard'] },
  { label: 'Find authors', screens: ['New extraction', 'Jobs', 'Open Access'] },
  { label: 'Contacts', screens: ['Contacts', 'Review queue', 'Exports'] },
  { label: 'Email', screens: ['Templates'] },
  { label: 'Replies', screens: ['Inbox'] },
  { label: 'Settings', screens: ['Settings', 'Sources', 'Usage', 'Audit'] },
]
export const menuGroup = (screen: Screen) => menu.find(group => group.screens.includes(screen))!

export function MainMenu({ screen, open }: { screen: Screen; open: (screen: Screen) => void }) {
  const current = menuGroup(screen)
  return <nav aria-label="Workspace" className="main-menu">{menu.map(group => <button key={group.label} aria-current={group === current ? (group.screens.length === 1 ? 'page' : 'true') : undefined} onClick={() => open(group.screens[0])}>{group.label}</button>)}</nav>
}
/** The pages inside one menu entry. Nothing is shown when there is only one. */
export function PageTabs({ screen, open }: { screen: Screen; open: (screen: Screen) => void }) {
  const group = menuGroup(screen)
  if (group.screens.length === 1) return null
  return <nav aria-label={group.label + ' pages'} className="page-tabs">{group.screens.map(item => <button key={item} aria-current={item === screen ? 'page' : undefined} onClick={() => open(item)}>{screenText[item].title}</button>)}</nav>
}
