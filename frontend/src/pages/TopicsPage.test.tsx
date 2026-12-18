import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'

import { TOPIC_LIST, mockApi } from '../test/api'
import { TopicsPage } from './TopicsPage'

function renderPage(path = '/topics') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/topics" element={<TopicsPage />} />
          <Route path="/topics/:id" element={<p>topic page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('TopicsPage', () => {
  it('lists topics in two or more meetings, and all on request', async () => {
    const { calls } = mockApi({ 'GET /topics': TOPIC_LIST })
    renderPage()
    expect(await screen.findByRole('link', { name: 'Pricing change' })).toHaveAttribute(
      'href',
      '/topics/3',
    )
    expect(screen.getByText('Moving to per-seat pricing.')).toBeInTheDocument()
    expect(screen.getByText(/2 meetings/)).toBeInTheDocument()
    expect(screen.getByText('1 more topic is in one meeting only')).toBeInTheDocument()
    expect(calls.at(-1)?.url).toBe('/api/topics?min_meetings=2')

    await userEvent.click(screen.getByRole('checkbox', { name: 'In 2 or more meetings' }))
    await waitFor(() => expect(calls.at(-1)?.url).toBe('/api/topics?min_meetings=0'))
  })

  it('finds topics for older meetings, shows progress and stops', async () => {
    let running = false
    const { calls } = mockApi({
      'GET /topics': () => ({
        ...TOPIC_LIST,
        untagged: running ? 2 : 3,
        backfill: { ...TOPIC_LIST.backfill, running, done: 1, total: 3 },
      }),
      'POST /topics/backfill': () => {
        running = true
        return { ...TOPIC_LIST.backfill, running: true, total: 3 }
      },
      'DELETE /topics/backfill': () => ({ ...TOPIC_LIST.backfill, running: true, total: 3 }),
    })
    renderPage()
    expect(await screen.findByText(/3 finished meetings have no topics yet/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Find topics' }))
    expect(await screen.findByText(/Finding topics… 1 of 3 meetings/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(calls.some((c) => c.method === 'DELETE' && c.url === '/api/topics/backfill')).toBe(true)
  })

  it('lists failed scans with Retry', async () => {
    let failed = [
      {
        meeting_id: 'm9',
        meeting_title: 'Vendor call',
        error: 'unavailable',
        scanned_at: '2026-12-16T10:00:00Z',
      },
    ]
    const { calls } = mockApi({
      'GET /topics': () => ({ ...TOPIC_LIST, failed }),
      'POST /meetings/m9/topics/scan': () => {
        failed = []
        return { meeting_id: 'm9', topics: [], scan: null, busy: false }
      },
    })
    renderPage()
    expect(await screen.findByText("Anthropic couldn't be reached")).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry Vendor call' }))
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/m9/topics/scan'))).toBe(true)
    await waitFor(() => expect(screen.queryByText('Vendor call')).not.toBeInTheDocument())
  })

  it('explains an empty list', async () => {
    mockApi({ 'GET /topics': { ...TOPIC_LIST, topics: [], hidden: 0 } })
    renderPage()
    expect(await screen.findByText(/No topics yet/)).toBeInTheDocument()
  })
})
