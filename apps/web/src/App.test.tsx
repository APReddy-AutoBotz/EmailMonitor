import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import App from './App'
describe('truthful signed-out operator shell', () => {
  it('requires a real current session instead of inserting contacts or metrics', () => {
    const html = renderToStaticMarkup(<App />)
    expect(html).toContain('Sign in')
    expect(html).toContain('Checking whether you are signed in')
    expect(html).toContain('This is sample data. No live websites are read')
    expect(html).toContain('email can go only to your own test addresses')
    expect(html).toContain('No contacts are shown before you sign in')
    expect(html).toContain('href="#main"')
    expect(html).toContain('An address is shown only when an article published it')
    expect(html).not.toContain('mailto:')
    expect(html).not.toContain('Mira Rao')
    expect(html).not.toContain('Export ready')
  })
})
