import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { describe, expect, it } from 'vitest'

import type { LibraryMessage, ThreadSummary, ThreadView } from '../lib/types'
import { mockApi } from '../test/api'
import { AskPage } from './AskPage'

const THREAD: ThreadSummary = {
  id: 't1',
  title: 'Pricing',
  filters: { date_from: null, date_to: null, meeting_type: null },
  created_at: '2026-12-09T10:00:00Z',
  updated_at: '2026-12-09T10:00:00Z',
}

function message(overrides: Partial<LibraryMessage>): LibraryMessage {
  return {
    id: 2,
    role: 'assistant',
    text: 'The price stays at $40.',
    citations: [],
    sources: [],
    not_found: false,
    partial: false,
    sources_deleted: false,
    created_at: '2026-12-09T10:00:00Z',
    ...overrides,
  }
}

const QUESTION = message({ id: 1, role: 'user', text: 'What about pricing?' })
const ANSWER = message({
  citations: [
    { meeting_id: 'm1', segment_id: 10, start_ms: 65_000 },
    { meeting_id: 'm2', segment_id: 20, start_ms: 0 },
  ],
  sources: [
    { meeting_id: 'm1', title: 'Pricing review', date: '2026-12-07T15:00:00Z' },
    { meeting_id: 'm2', title: 'Launch sync', date: '2026-12-08T15:00:00Z' },
  ],
})

const view = (messages: LibraryMessage[], thread = THREAD): ThreadView => ({
  thread,
  messages,
  busy: false,
})

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>
}

function renderPage(path = '/ask') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/ask" element={<AskPage />} />
          <Route path="/ask/:threadId" element={<AskPage />} />
          <Route path="/meetings/:id" element={<p>meeting page</p>} />
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('AskPage', () => {
  it('starts a conversation with the chosen filters and shows linked sources', async () => {
    const { calls } = mockApi({
      'GET /chat/threads': [],
      'POST /chat/threads': view([]),
      'POST /chat/threads/t1/messages': [QUESTION, ANSWER],
      'GET /chat/threads/t1': view([QUESTION, ANSWER]),
    })
    renderPage()
    await userEvent.click(
      await screen.findByRole('button', { name: 'What did we decide about pricing?' }),
    )
    const input = screen.getByLabelText('Your question')
    expect(input).toHaveValue('What did we decide about pricing?')
    await userEvent.clear(input)
    await userEvent.selectOptions(screen.getByLabelText('Meeting type to search'), 'technical')
    await userEvent.type(input, 'What about pricing?{Enter}')

    const answer = await screen.findByTestId('library-answer')
    expect(within(answer).getByText('The price stays at $40.')).toBeInTheDocument()
    expect(within(answer).getByRole('link', { name: 'Pricing review' })).toHaveAttribute(
      'href',
      '/meetings/m1',
    )
    expect(
      within(answer).getByRole('link', { name: 'Open Pricing review at 01:05' }),
    ).toHaveAttribute('href', '/meetings/m1?segment=10')
    expect(within(answer).getByRole('link', { name: 'Open Launch sync at 00:00' })).toHaveAttribute(
      'href',
      '/meetings/m2?segment=20',
    )
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/ask/t1'))

    const created = calls.find((c) => c.method === 'POST' && c.url === '/api/chat/threads')
    expect(created?.body).toEqual({
      filters: { date_from: null, date_to: null, meeting_type: 'technical' },
    })
    expect(calls.find((c) => c.url === '/api/chat/threads/t1/messages')?.body).toEqual({
      question: 'What about pricing?',
    })
  })

  it('keeps the question after an error and reuses the new conversation on retry', async () => {
    let attempts = 0
    const { calls } = mockApi({
      'GET /chat/threads': [],
      'POST /chat/threads': view([]),
      'POST /chat/threads/t1/messages': () => {
        attempts += 1
        return attempts === 1
          ? Response.json({ detail: "Can't reach Anthropic right now." }, { status: 503 })
          : [QUESTION, ANSWER]
      },
      'GET /chat/threads/t1': view([QUESTION, ANSWER]),
    })
    renderPage()
    const input = await screen.findByLabelText('Your question')
    await userEvent.type(input, 'What about pricing?{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent("Can't reach Anthropic")
    expect(input).toHaveValue('What about pricing?')

    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByTestId('library-answer')).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST' && c.url === '/api/chat/threads')).toHaveLength(
      1,
    )
  })

  it('shows not-found, partial and deleted-source answers plainly', async () => {
    mockApi({
      'GET /chat/threads': [THREAD],
      'GET /chat/threads/t1': view([
        QUESTION,
        message({ id: 2, text: "I couldn't find that in your meetings.", not_found: true }),
        message({ id: 3, partial: true, sources_deleted: true }),
      ]),
    })
    renderPage('/ask/t1')
    const answers = await screen.findAllByTestId('library-answer')
    expect(answers).toHaveLength(2)
    const [notFound, partial] = answers as [HTMLElement, HTMLElement]
    expect(within(notFound).getByText("I couldn't find that in your meetings.")).toHaveClass(
      'italic',
    )
    expect(within(partial).getByText(/More meetings matched/)).toBeInTheDocument()
    expect(within(partial).getByText(/has since been deleted/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Pricing' })).toHaveAttribute('href', '/ask/t1')
  })

  it('saves filter changes on an existing conversation', async () => {
    const { calls } = mockApi({
      'GET /chat/threads': [THREAD],
      'GET /chat/threads/t1': view([]),
      'PATCH /chat/threads/t1': {
        ...THREAD,
        filters: { ...THREAD.filters, meeting_type: 'standup' },
      },
    })
    renderPage('/ask/t1')
    await userEvent.selectOptions(await screen.findByLabelText('Meeting type to search'), 'standup')
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({
        filters: { date_from: null, date_to: null, meeting_type: 'standup' },
      }),
    )
    expect(screen.getByLabelText('Meeting type to search')).toHaveValue('standup')
  })

  it('renames and deletes a conversation', async () => {
    const { calls } = mockApi({
      'GET /chat/threads': [THREAD],
      'GET /chat/threads/t1': view([]),
      'PATCH /chat/threads/t1': { ...THREAD, title: 'Prices 2027' },
      'DELETE /chat/threads/t1': () => new Response(null, { status: 204 }),
    })
    renderPage('/ask/t1')
    await userEvent.click(await screen.findByRole('button', { name: 'Rename conversation' }))
    const name = screen.getByLabelText('Conversation name')
    await userEvent.clear(name)
    await userEvent.type(name, 'Prices 2027{Enter}')
    expect(await screen.findByRole('heading', { name: 'Prices 2027' })).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ title: 'Prices 2027' })

    await userEvent.click(screen.getByRole('button', { name: 'Delete conversation' }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/ask$/))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true)
  })
})
