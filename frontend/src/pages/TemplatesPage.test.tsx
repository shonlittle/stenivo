import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import type { Template } from '../lib/types'
import { TEMPLATES, mockApi } from '../test/api'
import { TemplatesPage } from './TemplatesPage'

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <TemplatesPage />
    </QueryClientProvider>,
  )
}

const MINE: Template = {
  ...(TEMPLATES[2] as Template),
  id: 'stand-up-copy',
  name: 'Stand-up (copy)',
  is_builtin: false,
}

describe('TemplatesPage', () => {
  it('built-ins are read-only; duplicating opens the editor for the copy', async () => {
    let list: Template[] = TEMPLATES as Template[]
    const { calls } = mockApi({
      'GET /templates': () => list,
      'POST /templates': () => {
        list = [...list, MINE]
        return MINE
      },
      'PATCH /templates/stand-up-copy': (init) => {
        const patch = JSON.parse(String(init?.body)) as Partial<Template>
        list = list.map((t) => (t.id === MINE.id ? { ...t, ...patch } : t))
        return list.find((t) => t.id === MINE.id)
      },
    })
    renderPage()
    const standup = await screen.findByRole('article', { name: 'Stand-up' })
    expect(within(standup).getByText('Built in · read-only')).toBeInTheDocument()
    expect(within(standup).queryByRole('button', { name: /^Edit/ })).not.toBeInTheDocument()

    await userEvent.click(within(standup).getByRole('button', { name: 'Duplicate Stand-up' }))
    const form = await screen.findByRole('form', { name: 'Edit Stand-up (copy)' })
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({ from_id: 'standup' })

    // Rename a section, move it first, remove another and add one.
    const titles = within(form).getAllByLabelText('Title')
    await userEvent.clear(titles[1]!)
    await userEvent.type(titles[1]!, 'Stuck on')
    await userEvent.click(within(form).getByRole('button', { name: 'Move Stuck on up' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Remove Yesterday / today' }))
    await userEvent.click(within(form).getByRole('button', { name: 'Add section' }))
    await userEvent.clear(within(form).getByLabelText('Name'))
    await userEvent.type(within(form).getByLabelText('Name'), 'Team sync')
    await userEvent.click(within(form).getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const patch = calls.find((c) => c.method === 'PATCH')?.body as {
      name: string
      definition: Template['definition']
    }
    expect(patch.name).toBe('Team sync')
    expect(patch.definition.sections.map((s) => [s.kind, s.title])).toEqual([
      ['risk', 'Stuck on'],
      ['discussion_point', 'Discussion point'], // the first kind not in use
    ])
    expect(await screen.findByRole('article', { name: 'Team sync' })).toBeInTheDocument()
  })

  it('the editor refuses an empty title and keeps at least one section', async () => {
    mockApi({ 'GET /templates': [...TEMPLATES, MINE] })
    renderPage()
    const mine = await screen.findByRole('article', { name: 'Stand-up (copy)' })
    await userEvent.click(within(mine).getByRole('button', { name: 'Edit Stand-up (copy)' }))
    const form = screen.getByRole('form', { name: 'Edit Stand-up (copy)' })
    await userEvent.click(within(form).getByRole('button', { name: 'Remove Blockers' }))
    expect(within(form).getByRole('button', { name: 'Remove Yesterday / today' })).toBeDisabled()
    await userEvent.clear(within(form).getByLabelText('Title'))
    expect(within(form).getByRole('alert')).toHaveTextContent('Every section needs a title.')
    expect(within(form).getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('deletes a custom template after confirming', async () => {
    let list: Template[] = [...(TEMPLATES as Template[]), MINE]
    const { calls } = mockApi({
      'GET /templates': () => list,
      'GET /settings': {},
      'DELETE /templates/stand-up-copy': () => {
        list = TEMPLATES as Template[]
        return new Response(null, { status: 204 })
      },
    })
    renderPage()
    const mine = await screen.findByRole('article', { name: 'Stand-up (copy)' })
    await userEvent.click(within(mine).getByRole('button', { name: 'Delete Stand-up (copy)' }))
    const dialog = screen.getByRole('dialog', { name: /Delete “Stand-up \(copy\)”/ })
    expect(dialog).toHaveTextContent('will use the General template')
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete template' }))
    await waitFor(() =>
      expect(screen.queryByRole('article', { name: 'Stand-up (copy)' })).not.toBeInTheDocument(),
    )
  })
})
