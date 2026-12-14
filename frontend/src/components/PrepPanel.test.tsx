import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import type { PrepBrief, PrepState } from '../lib/types'
import { mockApi } from '../test/api'
import { PrepPanel } from './PrepPanel'

function renderPanel(copy = vi.fn().mockResolvedValue(undefined)) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <PrepPanel meetingId="m1" copy={copy} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return copy
}

const BRIEF: PrepBrief = {
  points: [{ text: 'Dana owes the proposal', meeting_ids: ['a'], note_ids: [1] }],
  agenda: ['Proposal status', 'Pilot dates'],
  removed: 1,
  related_ids: ['a', 'b'],
  model: 'demo',
  created_at: '2026-12-13T10:00:00Z',
}

function state(overrides: Partial<PrepState> = {}): PrepState {
  return {
    meeting_id: 'm1',
    related: [
      {
        id: 'a',
        title: 'Budget review',
        when: '2026-12-10T10:00:00Z',
        reasons: ['with Dana Reyes'],
        excluded: false,
      },
      {
        id: 'b',
        title: 'Weekly sync #12',
        when: '2026-12-03T10:00:00Z',
        reasons: ['with Dana Reyes', 'same series'],
        excluded: false,
      },
    ],
    action_items: [
      {
        note_id: 1,
        meeting_id: 'a',
        meeting_title: 'Budget review',
        text: 'Send the proposal',
        owner: 'Dana',
        due_date: '2026-12-11',
        due_text: 'by Friday',
        due_group: 'overdue',
      },
    ],
    decisions: [
      { note_id: 4, meeting_id: 'b', meeting_title: 'Weekly sync #12', text: 'Four-week pilot' },
    ],
    open_questions: [],
    brief: null,
    stale: false,
    busy: false,
    ready: true,
    reason: null,
    ...overrides,
  }
}

describe('PrepPanel', () => {
  it('explains when there are no earlier meetings', async () => {
    mockApi({
      'GET /meetings/m1/prep': state({
        related: [],
        action_items: [],
        decisions: [],
        ready: false,
        reason: 'No earlier meetings with these people or this series in the last 90 days.',
      }),
    })
    renderPanel()
    expect(await screen.findByText(/No earlier meetings/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Write brief' })).not.toBeInTheDocument()
  })

  it('lists related meetings and what is still open', async () => {
    mockApi({ 'GET /meetings/m1/prep': state() })
    renderPanel()
    const related = await screen.findByRole('region', { name: 'Earlier meetings' })
    expect(within(related).getByRole('link', { name: 'Budget review' })).toHaveAttribute(
      'href',
      '/meetings/a',
    )
    expect(within(related).getByText(/with Dana Reyes, same series/)).toBeInTheDocument()
    const actions = screen.getByRole('region', { name: 'Open action items' })
    expect(actions).toHaveTextContent('Send the proposal')
    expect(actions).toHaveTextContent('Dana')
    expect(within(actions).getByText('Overdue')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Decisions' })).toHaveTextContent('Four-week pilot')
    expect(screen.queryByRole('region', { name: 'Open questions' })).not.toBeInTheDocument()
  })

  it('writes a brief, copies the agenda and shows removed points', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/prep': state(),
      'POST /meetings/m1/prep': state({ brief: BRIEF }),
    })
    const copy = renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: 'Write brief' }))
    const points = await screen.findByRole('list', { name: 'Brief' })
    expect(points).toHaveTextContent('Dana owes the proposal')
    expect(within(points).getByRole('link', { name: 'Budget review' })).toBeInTheDocument()
    expect(screen.getByText(/1 point was removed/)).toBeInTheDocument()
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: 'Copy agenda' }))
    expect(copy).toHaveBeenCalledWith('- Proposal status\n- Pilot dates')
    expect(screen.getByRole('button', { name: 'Rewrite' })).toBeInTheDocument()
  })

  it('leaves a meeting out and says the brief is out of date', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/prep': state({ brief: BRIEF }),
      'PATCH /meetings/m1/prep/related': state({
        brief: BRIEF,
        stale: true,
        decisions: [],
        related: state().related.map((r) => ({ ...r, excluded: r.id === 'b' })),
      }),
    })
    renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: 'Leave out Weekly sync #12' }))
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({
      meeting_id: 'b',
      excluded: true,
    })
    expect(await screen.findByText(/earlier meetings changed/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Include Weekly sync #12' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(screen.queryByRole('region', { name: 'Decisions' })).not.toBeInTheDocument()
  })

  it('asks before discarding the brief', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/prep': state({ brief: BRIEF }),
      'DELETE /meetings/m1/prep': new Response(null, { status: 204 }),
    })
    renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: 'Discard' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Discard brief' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true)
  })

  it('shows errors from writing', async () => {
    mockApi({
      'GET /meetings/m1/prep': state(),
      'POST /meetings/m1/prep': new Response(
        JSON.stringify({ detail: 'Add an Anthropic API key in Settings to write prep briefs.' }),
        { status: 409, headers: { 'Content-Type': 'application/json' } },
      ),
    })
    renderPanel()
    await userEvent.click(await screen.findByRole('button', { name: 'Write brief' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Add an Anthropic API key')
  })
})
