import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { APP_INFO, mockApi } from '../test/api'
import { AppShell } from './AppShell'

function mockWidth(narrow: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches: query.includes('max-width: 960px') ? narrow : false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  )
}

function renderShell() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route element={<AppShell />}>
            <Route index element={<p>page</p>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  delete window.pywebview
})

describe('AppShell', () => {
  it('collapses to an icon rail on narrow windows and can expand', async () => {
    mockWidth(true)
    mockApi({
      'GET /info': APP_INFO,
      'GET /session': { meeting_id: null },
      'GET /reminders': { reminders: [] },
    })
    renderShell()
    expect(screen.queryByText("Be present. I'll take notes.")).not.toBeInTheDocument()
    const link = screen.getByRole('link', { name: 'Settings' }) // label kept for screen readers
    expect(link).toHaveAttribute('title', 'Settings')
    await userEvent.click(screen.getByRole('button', { name: 'Expand sidebar' }))
    expect(screen.getByText("Be present. I'll take notes.")).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Collapse sidebar' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('is expanded on wide windows and offers a skip link', () => {
    mockWidth(false)
    mockApi({
      'GET /info': APP_INFO,
      'GET /session': { meeting_id: null },
      'GET /reminders': { reminders: [] },
    })
    renderShell()
    expect(screen.getByText("Be present. I'll take notes.")).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Skip to content' })).toHaveAttribute('href', '#main')
    expect(screen.queryByRole('button', { name: 'Keep window on top' })).not.toBeInTheDocument()
  })

  it('in the desktop app: keeps the window on top and mirrors the title', async () => {
    mockWidth(false)
    const api = {
      set_on_top: vi.fn().mockResolvedValue(true),
      set_title: vi.fn().mockResolvedValue(undefined),
    }
    mockApi({
      'GET /info': APP_INFO,
      'GET /session': { meeting_id: 'm1' },
      'GET /reminders': { reminders: [] },
    })
    renderShell()
    act(() => {
      window.pywebview = { api }
      window.dispatchEvent(new Event('pywebviewready'))
    })
    const pin = await screen.findByRole('button', { name: 'Keep window on top' })
    expect(api.set_on_top).toHaveBeenLastCalledWith(false)
    await userEvent.click(pin)
    expect(api.set_on_top).toHaveBeenLastCalledWith(true)
    expect(pin).toHaveAttribute('aria-pressed', 'true')
    expect(localStorage.getItem('stenivo.onTop')).toBe('true')
    await waitFor(() => expect(api.set_title).toHaveBeenLastCalledWith('● REC — Stenivo'))
  })
})
