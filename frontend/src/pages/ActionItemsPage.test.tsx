import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { describe, expect, it } from 'vitest'

import type { ActionItem, ActionItemPage } from '../lib/types'
import { mockApi } from '../test/api'
import { ActionItemsPage } from './ActionItemsPage'

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/action-items']}>
        <ActionItemsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const meeting = (id: string, title: string, date: string) => ({
  id,
  title,
  meeting_type: 'general' as const,
  status: 'completed' as const,
  date,
})

function item(overrides: Partial<ActionItem>): ActionItem {
  return {
    id: 1,
    text: 'Send the proposal',
    status: 'open',
    owner: 'Dana',
    due_text: 'Friday',
    due_date: '2026-12-11',
    due_group: 'this_week',
    origin: 'ai',
    locked: false,
    evidence: [42],
    meeting: meeting('m2', 'Client call', '2026-12-09T12:00:00Z'),
    repeats: [],
    ...overrides,
  }
}

const OVERDUE = item({
  id: 7,
  text: 'Fix the login bug',
  owner: 'Sam',
  due_text: 'by Wednesday',
  due_date: '2026-12-09',
  due_group: 'overdue',
  meeting: meeting('m1', 'Stand-up', '2026-12-07T12:00:00Z'),
})
const REPEATED = item({
  repeats: [
    { note_id: 3, status: 'open', meeting: meeting('m0', 'Weekly', '2026-12-02T12:00:00Z') },
  ],
})
const UNDATED = item({
  id: 9,
  text: 'Update the wiki',
  owner: null,
  due_text: null,
  due_date: null,
  due_group: 'no_date',
  evidence: [],
})

function page(items: ActionItem[]): ActionItemPage {
  const counts = { overdue: 0, this_week: 0, later: 0, no_date: 0 }
  for (const i of items) counts[i.due_group] += 1
  return { items, total: items.length, counts, limit: 100, offset: 0 }
}

describe('ActionItemsPage', () => {
  it('groups open items by due date and links each to its meeting line', async () => {
    mockApi({
      'GET /action-items/owners': ['Dana', 'Sam'],
      'GET /action-items': page([OVERDUE, REPEATED, UNDATED]),
    })
    renderPage()
    const overdue = await screen.findByRole('region', { name: 'Overdue' })
    expect(within(overdue).getByText('Fix the login bug')).toBeInTheDocument()
    expect(within(overdue).getByRole('link', { name: 'Stand-up' })).toHaveAttribute(
      'href',
      '/meetings/m1?segment=42',
    )
    const week = screen.getByRole('region', { name: 'This week' })
    expect(within(week).getByText('Also in 1 meeting')).toBeInTheDocument()
    expect(within(week).getByText(/^Due /)).toHaveAttribute('title', 'Said: “Friday”')
    const undated = screen.getByRole('region', { name: 'No date' })
    expect(within(undated).getByRole('link', { name: 'Client call' })).toHaveAttribute(
      'href',
      '/meetings/m2',
    )
    expect(screen.getByRole('button', { name: 'Overdue · 1' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
    expect(screen.getByRole('status')).toHaveTextContent('3 items')
  })

  it('ticking a repeated item marks it done in every meeting', async () => {
    let items = [REPEATED]
    const { calls } = mockApi({
      'GET /action-items/owners': ['Dana'],
      'GET /action-items': () => page(items),
      'PATCH /meetings/': () => {
        items = []
        return {}
      },
    })
    renderPage()
    await userEvent.click(
      await screen.findByRole('checkbox', { name: 'Mark "Send the proposal" done' }),
    )
    await waitFor(() => expect(screen.getByText(/No open action items/)).toBeInTheDocument())
    const patches = calls.filter((c) => c.method === 'PATCH')
    expect(patches.map((c) => [c.url, c.body])).toEqual([
      ['/api/meetings/m2/notes/1', { status: 'done' }],
      ['/api/meetings/m0/notes/3', { status: 'done' }],
    ])
  })

  it('filters by owner and due, and edits owner and due date', async () => {
    const { calls } = mockApi({
      'GET /action-items/owners': ['Dana', 'Sam'],
      'GET /action-items': page([REPEATED]),
      'PATCH /meetings/m2/notes/1': {},
    })
    renderPage()
    await screen.findByText('Send the proposal')

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'No owner')
    await waitFor(() => expect(calls.some((c) => c.url.includes('no_owner=true'))).toBe(true))
    await userEvent.click(screen.getByRole('button', { name: 'This week · 1' }))
    await waitFor(() => expect(calls.some((c) => c.url.includes('due=this_week'))).toBe(true))

    await userEvent.click(screen.getByRole('button', { name: 'Edit "Send the proposal"' }))
    const form = screen.getByRole('form', { name: 'Edit action item' })
    expect(within(form).getByText('Said in the meeting: “Friday”')).toBeInTheDocument()
    await userEvent.clear(within(form).getByLabelText('Owner'))
    await userEvent.type(within(form).getByLabelText('Owner'), 'Alex')
    await userEvent.clear(within(form).getByLabelText('Due date'))
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({
        text: 'Send the proposal',
        owner: 'Alex',
        due_date: null,
      }),
    )
  })
})
