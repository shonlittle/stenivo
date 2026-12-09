import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { ChatMessage, ChatView } from '../lib/types'
import { mockApi } from '../test/api'
import { ChatPanel } from './ChatPanel'

function message(overrides: Partial<ChatMessage>): ChatMessage {
  return {
    id: 1,
    role: 'assistant',
    text: 'Dana owns QA.',
    evidence: [],
    not_in_meeting: false,
    partial: false,
    created_at: '2026-12-08T10:00:00Z',
    ...overrides,
  }
}

function view(messages: ChatMessage[]): ChatView {
  return { meeting_id: 'm1', messages, busy: false }
}

function renderPanel() {
  const onJump = vi.fn()
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ChatPanel
        meetingId="m1"
        segmentStart={(id) => (id === 10 ? 65_000 : undefined)}
        onJump={onJump}
      />
    </QueryClientProvider>,
  )
  return onJump
}

describe('ChatPanel', () => {
  it('suggests questions when the chat is empty', async () => {
    mockApi({ 'GET /meetings/m1/chat': view([]) })
    renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: 'What did we decide?' }))
    expect(screen.getByLabelText('Ask about this meeting')).toHaveValue('What did we decide?')
  })

  it('asks with Enter, shows the answer and jumps to its sources', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/chat': view([]),
      'POST /meetings/m1/chat': [
        message({ id: 1, role: 'user', text: 'Who owns QA?' }),
        message({ id: 2, evidence: [10, 99] }),
      ],
    })
    const onJump = renderPanel()
    const input = await screen.findByLabelText('Ask about this meeting')
    await userEvent.type(input, 'Who owns QA?{Enter}')

    expect(await screen.findByText('Dana owns QA.')).toBeInTheDocument()
    expect(calls.at(-1)).toMatchObject({
      method: 'POST',
      body: { question: 'Who owns QA?' },
    })
    expect(input).toHaveValue('')
    const list = screen.getByRole('list', { name: 'Questions and answers' })
    expect(within(list).getByText('Who owns QA?')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Show source at 01:05' }))
    await userEvent.click(screen.getByRole('button', { name: 'Show source at #99' }))
    expect(onJump.mock.calls).toEqual([[10], [99]])
  })

  it('shows "not in this meeting" answers and partial-transcript notes', async () => {
    mockApi({
      'GET /meetings/m1/chat': view([
        message({ id: 1, text: "That isn't in this meeting's transcript.", not_in_meeting: true }),
        message({ id: 2, text: 'Late answer.', evidence: [10], partial: true }),
      ]),
    })
    renderPanel()
    expect(await screen.findByText("That isn't in this meeting's transcript.")).toHaveClass(
      'italic',
    )
    expect(screen.getByText(/latest part of a very long transcript/)).toBeInTheDocument()
  })

  it('keeps the question and shows the error when asking fails', async () => {
    mockApi({
      'GET /meetings/m1/chat': view([]),
      'POST /meetings/m1/chat': () =>
        Response.json(
          { detail: 'Add an Anthropic API key in Settings to ask about meetings.' },
          { status: 409 },
        ),
    })
    renderPanel()
    const input = await screen.findByLabelText('Ask about this meeting')
    await userEvent.type(input, 'Hello?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(/Add an Anthropic API key/)
    expect(input).toHaveValue('Hello?')
  })

  it('does not send an empty question', async () => {
    const { calls } = mockApi({ 'GET /meetings/m1/chat': view([]) })
    renderPanel()
    await userEvent.type(await screen.findByLabelText('Ask about this meeting'), '   {Enter}')
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0)
  })

  it('clears the chat after confirming', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/chat': view([
        message({ id: 1, role: 'user', text: 'Who owns QA?' }),
        message({ id: 2 }),
      ]),
      'DELETE /meetings/m1/chat': () => new Response(null, { status: 204 }),
    })
    renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: /Clear chat/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Clear' }))

    expect(calls.at(-1)?.method).toBe('DELETE')
    expect(await screen.findByRole('button', { name: 'What did we decide?' })).toBeInTheDocument()
    expect(screen.queryByText('Dana owns QA.')).not.toBeInTheDocument()
  })
})
