import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'

import { TOPIC_LIST, mockApi } from '../test/api'
import { TopicChips } from './TopicChips'

const DONE = { status: 'done', error: null, scanned_at: '2026-12-16T10:00:00Z' }
const TOPICS = {
  meeting_id: 'm1',
  topics: [
    { id: 3, name: 'Pricing change', source: 'ai' },
    { id: 5, name: 'Launch', source: 'user' },
  ],
  scan: DONE,
  busy: false,
}

function renderChips() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TopicChips meetingId="m1" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('TopicChips', () => {
  it('links each topic and removes one', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/topics': TOPICS,
      'PUT /meetings/m1/topics': { ...TOPICS, topics: [TOPICS.topics[1]] },
      'GET /topics': TOPIC_LIST,
    })
    renderChips()
    expect(await screen.findByRole('link', { name: 'Pricing change' })).toHaveAttribute(
      'href',
      '/topics/3',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Remove topic Pricing change' }))
    await waitFor(() =>
      expect(screen.queryByRole('link', { name: 'Pricing change' })).not.toBeInTheDocument(),
    )
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ topic_ids: [5], new_names: [] })
  })

  it('adds an existing topic by name, or a new one', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/topics': { ...TOPICS, topics: [] },
      'PUT /meetings/m1/topics': (init) => {
        const body = JSON.parse(String(init?.body)) as { topic_ids: number[] }
        return {
          ...TOPICS,
          topics: body.topic_ids.map((id) => ({ id, name: 'x', source: 'user' })),
        }
      },
      'GET /topics': TOPIC_LIST,
    })
    renderChips()
    expect(await screen.findByText('No topics')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Add topic' }))
    await userEvent.type(screen.getByRole('combobox', { name: 'Topic name' }), 'pricing CHANGE')
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/topics?min_meetings=0')).toBe(true),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
        topic_ids: [3],
        new_names: [],
      }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Add topic' }))
    await userEvent.type(screen.getByRole('combobox', { name: 'Topic name' }), 'Budget{Enter}')
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'PUT').at(-1)?.body).toEqual({
        topic_ids: [3],
        new_names: ['Budget'],
      }),
    )
  })

  it('offers Retry after a failed scan', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/topics': {
        ...TOPICS,
        topics: [],
        scan: { ...DONE, status: 'failed', error: 'rate_limited' },
      },
      'POST /meetings/m1/topics/scan': TOPICS,
    })
    renderChips()
    expect(await screen.findByText(/rate limit was reached/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('link', { name: 'Launch' })).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'POST')).toBe(true)
  })

  it('says when topics are being found', async () => {
    mockApi({ 'GET /meetings/m1/topics': { ...TOPICS, topics: [], scan: null, busy: true } })
    renderChips()
    expect(await screen.findByText('Finding topics…')).toBeInTheDocument()
  })
})
