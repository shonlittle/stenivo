import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { MeetingDetail } from '../lib/types'
import { mockApi } from '../test/api'
import { PeoplePanel } from './PeoplePanel'

const MEETING = {
  id: 'm1',
  participants: [
    { id: 1, display_name: 'Ana', email: null, role: null },
    { id: 2, display_name: 'Bo', email: null, role: 'PM' },
  ],
} as unknown as MeetingDetail

const SPEAKERS = [
  { source: 'mic', speaker_label: 'Me', segments: 3, participant_id: null },
  { source: 'system', speaker_label: 'Others', segments: 5, participant_id: 2 },
]

function renderPanel(onChanged = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <PeoplePanel meeting={MEETING} onChanged={onChanged} />
    </QueryClientProvider>,
  )
  return onChanged
}

describe('PeoplePanel', () => {
  it('matches a speaker label to a participant', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/speakers': SPEAKERS,
      'PUT /meetings/m1/speakers': [{ ...SPEAKERS[0], participant_id: 1 }, SPEAKERS[1]],
    })
    const onChanged = renderPanel()
    const others = await screen.findByLabelText('Who is Others?')
    expect(others).toHaveValue('2')
    await userEvent.selectOptions(screen.getByLabelText('Who is Me?'), 'Ana')
    expect(calls.at(-1)?.body).toEqual({
      assignments: [{ source: 'mic', speaker_label: 'Me', participant_id: 1 }],
    })
    expect(onChanged).toHaveBeenCalled()
    expect(screen.getByLabelText('Who is Me?')).toHaveValue('1')
  })

  it('edits participants and keeps ids of the ones it kept', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/speakers': SPEAKERS,
      'PATCH /meetings/m1': {
        ...MEETING,
        participants: [
          { id: 2, display_name: 'Bo', email: null, role: 'PM' },
          { id: 3, display_name: 'Cy', email: 'cy@example.com', role: null },
        ],
      },
    })
    renderPanel()
    const save = screen.getByRole('button', { name: 'Save participants' })
    expect(save).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Remove Ana' }))
    await userEvent.click(screen.getByRole('button', { name: /Add participant/ }))
    expect(save).toBeDisabled() // a blank name can't be saved
    await userEvent.type(screen.getByLabelText('Name 2'), 'Cy')
    await userEvent.type(screen.getByLabelText('Email 2'), 'cy@example.com')
    await userEvent.click(save)
    expect(await screen.findByText('Saved')).toBeInTheDocument()
    const patch = calls.find((c) => c.method === 'PATCH')
    expect(patch?.body).toEqual({
      participants: [
        { id: 2, display_name: 'Bo', email: null, role: 'PM' },
        { display_name: 'Cy', email: 'cy@example.com', role: null },
      ],
    })
  })
})
