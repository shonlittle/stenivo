import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { initialLive, reduceLive } from '../lib/live'
import type { ImportView, SessionSnapshot } from '../lib/types'
import { ImportBanner } from './ImportBanner'

const VIEW: ImportView = {
  state: 'running',
  position_ms: 25_000,
  duration_ms: 100_000,
  seconds_left: 240,
  message: null,
}

function show(progress: ImportView | null) {
  const onCancel = vi.fn()
  const onRetry = vi.fn()
  render(<ImportBanner progress={progress} busy={false} onCancel={onCancel} onRetry={onRetry} />)
  return { onCancel, onRetry }
}

describe('ImportBanner', () => {
  it('shows how far it is and can be cancelled', async () => {
    const { onCancel } = show(VIEW)
    expect(screen.getByText(/25% · about 4 min left/)).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Import progress' })).toHaveAttribute(
      'aria-valuenow',
      '25',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Cancel import' }))
    expect(onCancel).toHaveBeenCalled()
  })

  it('says when it waits for a recording', () => {
    show({ ...VIEW, state: 'waiting', seconds_left: null })
    expect(screen.getByText(/Waiting at 25% while a meeting is being recorded/)).toBeInTheDocument()
  })

  it('says why it stopped and offers another try', async () => {
    const { onRetry } = show({ ...VIEW, state: 'failed', message: 'Something broke.' })
    expect(screen.getByRole('alert')).toHaveTextContent('Something broke.')
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(onRetry).toHaveBeenCalled()
  })

  it('follows live progress events', () => {
    const snapshot = { status: 'importing', live: false, sources: [] } as unknown as SessionSnapshot
    const start = { ...initialLive(), snapshot }
    const next = reduceLive(start, { type: 'import.progress', seq: 1, progress: VIEW }, 0)
    expect(next.snapshot?.importing).toEqual(VIEW)
  })
})
