import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import { App } from './App'
import { APP_INFO, DEVICES, GENERAL, RETENTION, SETTINGS, mockApi } from './test/api'

const ROUTES = {
  'GET /info': APP_INFO,
  'GET /devices': DEVICES,
  'GET /transcription': {
    provider: 'faster-whisper',
    is_local: true,
    model: 'base',
    state: 'ready',
    message: null,
  },
  'GET /session': { meeting_id: null },
  'GET /reminders': { reminders: [] },
  'GET /settings/credentials': [{ provider: 'anthropic', configured: false, source: 'none' }],
  'GET /settings': SETTINGS,
  'GET /retention': RETENTION,
  'GET /templates': [GENERAL],
  'GET /meetings': { items: [], total: 0, limit: 25, offset: 0 },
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
    mockApi(ROUTES)
    renderApp()
    const nav = screen.getByRole('navigation', { name: 'Main' })
    for (const label of ['New Meeting', 'Meeting History', 'Templates', 'Settings']) {
      expect(nav).toHaveTextContent(label)
    }
    expect(await screen.findByRole('heading', { name: 'New meeting' })).toBeInTheDocument()
  })

  it('navigates between sections', async () => {
    mockApi(ROUTES)
    renderApp()
    await userEvent.click(screen.getByRole('link', { name: 'Settings' }))
    expect(await screen.findByRole('heading', { name: 'Settings' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Meeting History' }))
    expect(await screen.findByText(/No meetings yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Templates' }))
    expect(await screen.findByRole('heading', { name: 'General meeting' })).toBeInTheDocument()
  })

  it('labels local and external processing', async () => {
    mockApi(ROUTES)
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
    renderApp('/settings')
    const alerts = await screen.findAllByRole('alert')
    expect(alerts[0]).toHaveTextContent("Can't reach Stenivo")
  })

  it('shows a persistent recording indicator while a meeting records', async () => {
    mockApi({ ...ROUTES, 'GET /session': { meeting_id: 'abc' } })
    renderApp('/settings')
    const link = await screen.findByRole('link', { name: /recording/i })
    expect(link).toHaveAttribute('href', '/meetings/abc/live')
    expect(document.title).toBe('● REC — Stenivo')
  })

  it('toggles the theme', async () => {
    mockApi(ROUTES)
    renderApp('/settings')
    await userEvent.click(screen.getByRole('button', { name: /system theme/i }))
    await userEvent.click(screen.getByRole('button', { name: /light theme/i }))
    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('stenivo.theme')).toBe('dark')
  })
})
