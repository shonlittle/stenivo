import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'

import { TOPIC_LIST, mockApi } from '../test/api'
import { HistoryPage } from './HistoryPage'

const ITEM = {
  id: 'm1',
  title: 'Budget review',
  meeting_type: 'general',
  mode: 'virtual',
  status: 'completed',
  created_at: '2026-12-01T10:00:00Z',
  started_at: '2026-12-01T10:00:00Z',
  ended_at: '2026-12-01T10:45:00Z',
  duration_ms: 45 * 60_000,
  participants: ['Ana', 'Bo'],
  summary_preview: 'Agreed to cut travel costs.',
}

function renderPage(path = '/meetings') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/meetings" element={<HistoryPage />} />
          <Route path="/meetings/:id" element={<p>detail page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const listUrls = (calls: { method: string; url: string }[]) =>
  calls.filter((c) => c.method === 'GET' && c.url.startsWith('/api/meetings?')).map((c) => c.url)

describe('HistoryPage', () => {
  it('shows how far an import is', async () => {
    mockApi({
      'GET /meetings': {
        items: [{ ...ITEM, mode: 'imported', status: 'importing' }],
        total: 1,
        limit: 25,
        offset: 0,
      },
      'GET /imports': {
        meeting_id: 'm1',
        progress: {
          state: 'running',
          position_ms: 40,
          duration_ms: 100,
          seconds_left: 9,
          message: null,
        },
      },
    })
    renderPage()
    expect(await screen.findByText(/Importing 40%/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete Budget review' })).toBeDisabled()
  })

  it('lists meetings with preview, duration and people', async () => {
    mockApi({ 'GET /meetings': { items: [ITEM], total: 1, limit: 25, offset: 0 } })
    renderPage()
    expect(await screen.findByRole('link', { name: 'Budget review' })).toHaveAttribute(
      'href',
      '/meetings/m1',
    )
    expect(screen.getByText('Agreed to cut travel costs.')).toBeInTheDocument()
    expect(screen.getByText('45 min')).toBeInTheDocument()
    expect(screen.getByText('Ana, Bo')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('1 meeting')
  })

  it('searches, filters and sorts through the API', async () => {
    const { calls } = mockApi({ 'GET /meetings': { items: [], total: 0, limit: 25, offset: 0 } })
    renderPage()
    await screen.findByText(/No meetings yet/)
    await userEvent.type(screen.getByRole('searchbox'), 'budget')
    await waitFor(() => expect(listUrls(calls).some((u) => u.includes('q=budget'))).toBe(true))
    await userEvent.selectOptions(screen.getByLabelText('Status'), 'needs_attention')
    await userEvent.selectOptions(screen.getByLabelText('Sort'), 'title:asc')
    await waitFor(() => {
      const last = listUrls(calls).at(-1) ?? ''
      expect(last).toContain('q=budget')
      expect(last).toContain('status=needs_attention')
      expect(last).toContain('sort=title')
      expect(last).toContain('order=asc')
    })
    expect(await screen.findByText('No meetings match.')).toBeInTheDocument()
  })

  it('deletes a meeting only after confirming', async () => {
    let items = [ITEM]
    const { calls } = mockApi({
      'GET /meetings': () => ({ items, total: items.length, limit: 25, offset: 0 }),
      'DELETE /meetings/m1': () => {
        items = []
        return null
      },
    })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Budget review' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete this meeting?' })
    expect(dialog).toHaveTextContent('cannot be undone')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText(/No meetings yet/)).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(1)
  })

  it('cannot delete a meeting that is still recording', async () => {
    mockApi({
      'GET /meetings': {
        items: [{ ...ITEM, status: 'recording' }],
        total: 1,
        limit: 25,
        offset: 0,
      },
    })
    renderPage()
    expect(await screen.findByRole('button', { name: 'Delete Budget review' })).toBeDisabled()
    expect(screen.getByRole('link', { name: 'Budget review' })).toHaveAttribute(
      'href',
      '/meetings/m1/live',
    )
  })

  it('pages through long histories', async () => {
    const { calls } = mockApi({
      'GET /meetings': { items: [ITEM], total: 60, limit: 25, offset: 0 },
    })
    renderPage()
    expect(await screen.findByText('Page 1 of 3')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(listUrls(calls).at(-1)).toContain('offset=25'))
  })

  it('filters by topic', async () => {
    const { calls } = mockApi({
      'GET /meetings': { items: [ITEM], total: 1, limit: 25, offset: 0 },
      'GET /topics': TOPIC_LIST,
    })
    renderPage()
    await userEvent.selectOptions(await screen.findByLabelText('Topic'), 'Pricing change')
    await waitFor(() => expect(listUrls(calls).some((u) => u.includes('topic_id=3'))).toBe(true))
    expect(calls.some((c) => c.url === '/api/topics?min_meetings=1')).toBe(true)
  })
})
