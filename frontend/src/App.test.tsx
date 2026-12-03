import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import { App } from './App'

const info = {
  name: 'Stenivo',
  version: '0.1.0',
  processing: {
    transcription_provider: 'local',
    transcription_is_local: true,
    llm_provider: 'anthropic',
    llm_is_local: false,
  },
}

function renderApp(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('App shell', () => {
  it('shows main navigation and lands on New Meeting', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json(info))
    renderApp()

    const nav = screen.getByRole('navigation', { name: 'Main' })
    for (const label of ['New Meeting', 'Meeting History', 'Templates', 'Settings']) {
      expect(nav).toHaveTextContent(label)
    }
    expect(screen.getByRole('heading', { name: 'New Meeting' })).toBeInTheDocument()
  })

  it('navigates between sections', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json(info))
    renderApp()
    await userEvent.click(screen.getByRole('link', { name: 'Settings' }))
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument()
  })

  it('labels local and external processing', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json(info))
    renderApp()
    expect(await screen.findByTitle('Processed on this Mac')).toHaveTextContent(
      'Transcription: Local',
    )
    expect(screen.getByTitle('Sent to an external provider')).toHaveTextContent(
      'AI notes: External',
    )
  })

  it('shows a clear error when the backend is down', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('Failed to fetch'))
    renderApp()
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach the Stenivo backend')
  })

  it('toggles the theme', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(Response.json(info))
    renderApp()
    await userEvent.click(screen.getByRole('button', { name: /system theme/i }))
    await userEvent.click(screen.getByRole('button', { name: /light theme/i }))
    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('stenivo.theme')).toBe('dark')
  })
})
