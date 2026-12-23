import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { OneAppBanner } from './OneAppBanner'

describe('OneAppBanner', () => {
  it('names the app and records everything on request', async () => {
    const onWiden = vi.fn()
    const { rerender } = render(<OneAppBanner app="Zoom" busy={false} onWiden={onWiden} />)
    expect(screen.getByRole('status')).toHaveTextContent('Recording only the sound from Zoom.')
    await userEvent.click(screen.getByRole('button', { name: 'Record everything' }))
    expect(onWiden).toHaveBeenCalledOnce()
    rerender(<OneAppBanner app="Zoom" busy onWiden={onWiden} />)
    expect(screen.getByRole('button', { name: 'Record everything' })).toBeDisabled()
  })
})
