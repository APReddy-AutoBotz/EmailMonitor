import { Children, isValidElement, type ReactElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { ApiScope } from './client'
import { ArticleObservationDialog } from './jobArticleOutcomes'
import type { Context } from './ui'

vi.mock('react', async original => ({
  ...await original<typeof import('react')>(),
  useState: (initial: unknown) => [initial, vi.fn()],
  useRef: (initial: unknown) => ({ current: initial }),
  useEffect: vi.fn(),
}))

// The native dialog queues its close event; a fast reopen can run before it.
function setup() {
  const close = vi.fn()
  const queued: (() => void)[] = []
  const context = { scope: new ApiScope('00000000-0000-4000-8000-000000000001', 'synthetic-test-only'), revision: 0 } as unknown as Context
  const root = ArticleObservationDialog({ context, batch: '00000000-0000-4000-8000-000000000002', opener: {} as HTMLButtonElement, heading: { current: null }, close }) as ReactElement<Record<string, unknown>>
  const nativeClose = vi.fn(() => { queued.push(() => (root.props.onClose as () => void)()) })
  ;(root.props.ref as { current: unknown }).current = { close: nativeClose }
  const button = Children.toArray(root.props.children as ReactElement).find(child => isValidElement<{ className?: string }>(child) && child.props.className === 'close') as ReactElement<{ onClick: () => void }>
  return { root, close, nativeClose, button, flush: () => queued.splice(0).forEach(event => event()) }
}

describe('article observation dialog across the asynchronous native close event', () => {
  it('clears the selection synchronously and ignores the queued close of the same instance', () => {
    const state = setup()
    state.button.props.onClick()
    expect(state.nativeClose).toHaveBeenCalledTimes(1)
    expect(state.close).toHaveBeenCalledTimes(1) // Before any queued event: a reopen starts from no selection.
    state.flush()
    expect(state.close).toHaveBeenCalledTimes(1) // A late close cannot clear a newer selection.
  })
  it('handles Escape once through cancel and the following close', () => {
    const state = setup()
    ;(state.root.props.onCancel as () => void)()
    ;(state.root.props.onClose as () => void)()
    expect(state.close).toHaveBeenCalledTimes(1)
  })
})
