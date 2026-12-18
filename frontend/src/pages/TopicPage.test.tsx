import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'

import { TOPIC_LIST, mockApi } from '../test/api'
import { TopicPage } from './TopicPage'

const NOTE = { owner: null, due_date: null, due_text: null, status: null, resolution: null }

const DETAIL = {
  id: 3,
  name: 'Pricing change',
  description: 'Moving to per-seat pricing.',
  meetings: [
    {
      id: 'm2',
      title: 'Pricing check-in',
      when: '2026-12-16T10:00:00Z',
      source: 'ai',
      decisions: [{ ...NOTE, note_id: 21, kind: 'decision', text: 'Launch in March' }],
      open_questions: [],
      action_items: [],
    },
    {
      id: 'm1',
      title: 'Pricing kickoff',
      when: '2026-12-08T10:00:00Z',
      source: 'user',
      decisions: [],
      open_questions: [
        { ...NOTE, note_id: 12, kind: 'open_question', text: 'Do old customers keep it?' },
      ],
      action_items: [
        {
          ...NOTE,
          note_id: 11,
          kind: 'action_item',
          text: 'Draft the plan',
          owner: 'Dana',
          status: 'done',
        },
      ],
    },
  ],
}

const OTHERS = {
  ...TOPIC_LIST,
  topics: [
    ...TOPIC_LIST.topics,
    { id: 7, name: 'Pricing page', description: '', meetings: 1, last_date: null },
  ],
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/topics/3']}>
        <Routes>
          <Route path="/topics" element={<p>all topics</p>} />
          <Route path="/topics/:id" element={<TopicPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('TopicPage', () => {
  it('lists its meetings with their decisions, questions and action items', async () => {
    mockApi({ 'GET /topics/3': DETAIL, 'GET /topics': OTHERS })
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Pricing change' })).toBeInTheDocument()
    const cards = screen.getAllByRole('listitem').filter((li) => li.querySelector('time'))
    expect(cards.map((c) => within(c).getAllByRole('link')[0]?.textContent)).toEqual([
      'Pricing check-in',
      'Pricing kickoff',
    ])
    expect(screen.getByText('Launch in March')).toBeInTheDocument()
    expect(screen.getByText('Do old customers keep it?')).toBeInTheDocument()
    const task = screen.getByText(/Draft the plan/)
    expect(task).toHaveClass('line-through')
    expect(within(task).getByText('done')).toBeInTheDocument()
    expect(screen.getByText('added by you')).toBeInTheDocument()
  })

  it('renames and describes the topic', async () => {
    const { calls } = mockApi({
      'GET /topics/3': DETAIL,
      'GET /topics': OTHERS,
      'PATCH /topics/3': { ...DETAIL, name: 'Per-seat pricing', description: 'New' },
    })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Rename' }))
    const name = screen.getByRole('textbox', { name: 'Name' })
    await userEvent.clear(name)
    await userEvent.type(name, 'Per-seat pricing')
    const description = screen.getByRole('textbox', { name: 'Description' })
    await userEvent.clear(description)
    await userEvent.type(description, 'New')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { name: 'Per-seat pricing' })).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({
      name: 'Per-seat pricing',
      description: 'New',
    })
  })

  it('merges into another topic after a confirm', async () => {
    const { calls } = mockApi({
      'GET /topics/3': DETAIL,
      'GET /topics/7': { ...DETAIL, id: 7, name: 'Pricing page' },
      'GET /topics': OTHERS,
      'POST /topics/3/merge': { ...DETAIL, id: 7, name: 'Pricing page' },
    })
    renderPage()
    const select = await screen.findByLabelText('Merge into')
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(2))
    expect(within(select).queryByRole('option', { name: 'Pricing change' })).toBeNull()
    await userEvent.selectOptions(select, 'Pricing page')
    await userEvent.click(screen.getByRole('button', { name: 'Merge' }))
    const dialog = screen.getByRole('dialog', { name: 'Merge these topics?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Merge' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ into_id: 7 }),
    )
    expect(await screen.findByRole('heading', { name: 'Pricing page' })).toBeInTheDocument()
  })

  it('deletes after a confirm and goes back to the list', async () => {
    const { calls } = mockApi({
      'GET /topics/3': DETAIL,
      'GET /topics': OTHERS,
      'DELETE /topics/3': new Response(null, { status: 204 }),
    })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Delete topic' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete this topic?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText('all topics')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'DELETE')).toBe(true)
  })
})
