import { act, render, renderHook, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useAutosave } from '../hooks/useAutosave'
import { GAP_TEXT } from '../lib/live'
import { SessionControls } from './SessionControls'
import { TranscriptView } from './TranscriptView'

describe('SessionControls', () => {
  it('shows only the allowed actions and reports clicks', async () => {
    const onAction = vi.fn()
    render(
      <SessionControls
        status="recording"
        allowed={['pause', 'stop']}
        busy={false}
        onAction={onAction}
      />,
    )
    expect(screen.queryByRole('button', { name: /start/i })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Pause' }))
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(onAction.mock.calls).toEqual([['pause'], ['stop']])
  })

  it('labels resuming an interrupted meeting and disables while busy', () => {
    render(
      <SessionControls
        status="interrupted"
        allowed={['start', 'finish']}
        busy
        onAction={vi.fn()}
      />,
    )
    expect(screen.getByRole('button', { name: 'Resume recording' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Finish meeting' })).toBeDisabled()
  })

  it('offers a retry when the summary could not be written', async () => {
    const onAction = vi.fn()
    render(
      <SessionControls
        status="needs_attention"
        allowed={['finish']}
        busy={false}
        onAction={onAction}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Retry summary' }))
    expect(onAction).toHaveBeenCalledWith('finish')
  })
})

describe('TranscriptView', () => {
  it('renders finals, interim lines and gaps', () => {
    render(
      <TranscriptView
        segments={[
          {
            id: 1,
            source: 'system',
            speaker_label: 'Others',
            start_ms: 65_000,
            end_ms: 66_000,
            text: 'Ship it Friday',
            edited: false,
          },
          {
            id: 2,
            source: 'mic',
            speaker_label: '—',
            start_ms: 70_000,
            end_ms: 71_000,
            text: GAP_TEXT,
            edited: false,
          },
        ]}
        interims={{ mic: { speaker_label: 'Me', start_ms: 72_000, text: 'Sounds go' } }}
        emptyHint="nothing"
      />,
    )
    expect(screen.getByText('Ship it Friday')).toBeInTheDocument()
    expect(screen.getByText('01:05')).toBeInTheDocument()
    expect(screen.getByText(GAP_TEXT)).toHaveClass('italic')
    expect(screen.getByTestId('interim')).toHaveTextContent('Sounds go…')
    expect(screen.queryByText('nothing')).not.toBeInTheDocument()
  })
})

describe('useAutosave', () => {
  afterEach(() => vi.useRealTimers())

  it('debounces saves and reports progress', async () => {
    vi.useFakeTimers()
    const save = vi.fn().mockResolvedValue(undefined)
    const { result, rerender } = renderHook(({ v }) => useAutosave(v, save, 500), {
      initialProps: { v: 'a' },
    })
    expect(result.current).toBe('idle')
    rerender({ v: 'ab' })
    rerender({ v: 'abc' })
    expect(result.current).toBe('pending')
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500)
    })
    expect(save).toHaveBeenCalledTimes(1)
    expect(save).toHaveBeenCalledWith('abc')
    expect(result.current).toBe('saved')
  })

  it('flushes unsaved text on unmount', () => {
    const save = vi.fn().mockResolvedValue(undefined)
    const { rerender, unmount } = renderHook(({ v }) => useAutosave(v, save, 10_000), {
      initialProps: { v: 'a' },
    })
    rerender({ v: 'changed' })
    unmount()
    expect(save).toHaveBeenCalledWith('changed')
  })

  it('reports errors', async () => {
    vi.useFakeTimers()
    const save = vi.fn().mockRejectedValue(new Error('offline'))
    const { result, rerender } = renderHook(({ v }) => useAutosave(v, save, 100), {
      initialProps: { v: 'a' },
    })
    rerender({ v: 'b' })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100)
    })
    expect(result.current).toBe('error')
  })
})
