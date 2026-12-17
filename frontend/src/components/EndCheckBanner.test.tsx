import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { EndCheckBanner } from './EndCheckBanner'

function setup(reason: 'farewell' | 'silence' = 'farewell', silent = 60) {
  const onStop = vi.fn()
  const onKeep = vi.fn()
  render(
    <EndCheckBanner
      check={{ reason, seconds_left: 120, silent_seconds: silent }}
      secondsLeft={95.4}
      busy={false}
      onStop={onStop}
      onKeep={onKeep}
    />,
  )
  return { onStop, onKeep }
}

describe('EndCheckBanner', () => {
  it('asks, shows the countdown and takes focus', () => {
    setup()
    const region = screen.getByRole('region', { name: 'Has the meeting ended?' })
    expect(region).toHaveFocus()
    expect(region).toHaveTextContent('It sounds like everyone said goodbye.')
    expect(region).toHaveTextContent('Recording stops in 01:35 unless you keep it going.')
  })

  it('says how long it has been quiet', () => {
    setup('silence', 610)
    expect(screen.getByRole('region')).toHaveTextContent('Nobody has spoken for 10 minutes.')
  })

  it('answers with the buttons', async () => {
    const user = userEvent.setup()
    const { onStop, onKeep } = setup()
    await user.click(screen.getByRole('button', { name: 'Keep recording' }))
    expect(onKeep).toHaveBeenLastCalledWith(false)
    await user.click(screen.getByRole('button', { name: 'Don’t ask in this meeting' }))
    expect(onKeep).toHaveBeenLastCalledWith(true)
    await user.click(screen.getByRole('button', { name: 'Stop now' }))
    expect(onStop).toHaveBeenCalledOnce()
  })
})
