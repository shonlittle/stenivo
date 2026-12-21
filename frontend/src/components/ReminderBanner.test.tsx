import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Reminder } from '../lib/types'
import { APP_INFO, mockApi } from '../test/api'
import { ReminderBanner } from './ReminderBanner'

const REMINDER: Reminder = {
  id: 'sync@1',
  calendar_id: 'work',
  title: 'Pricing review',
  start: '2026-12-21T15:00:00Z',
  end: '2026-12-21T15:30:00Z',
  attendees: [
    { name: 'Ada Park', email: 'ada@example.com', me: false },
    { name: 'Ravi Shah', email: null, me: false },
    { name: 'Me', email: null, me: true },
  ],
  join_url: 'https://zoom.us/j/1',
  draft_id: null,
}

function Live() {
  const location = useLocation()
  const state = location.state as { error?: string } | null
  return (
    <p>
      live {location.pathname} {state?.error}
    </p>
  )
}

function setup(reminders: Reminder[] = [REMINDER], record: object = {}) {
  const api = mockApi({
    'GET /reminders': { reminders },
    'GET /info': APP_INFO,
    'POST /reminders/record': { meeting_id: 'm1', join_url: null, error: null, ...record },
    'POST /reminders/dismiss': () => new Response(null, { status: 204 }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/']}>
        <Routes>
          <Route index element={<ReminderBanner />} />
          <Route path="/meetings/:id/live" element={<Live />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return api
}

async function consent(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    await screen.findByRole('checkbox', {
      name: 'Participants know this meeting is being recorded',
    }),
  )
  await user.click(screen.getByRole('button', { name: 'Start recording' }))
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ReminderBanner', () => {
  it('shows nothing without reminders', async () => {
    const { calls } = setup([])
    await waitFor(() => expect(calls.some((c) => c.url === '/api/reminders')).toBe(true))
    expect(screen.queryByRole('region', { name: 'Meeting starting' })).not.toBeInTheDocument()
  })

  it('asks about the meeting that is starting', async () => {
    setup()
    const region = await screen.findByRole('region', { name: 'Meeting starting' })
    expect(region).toHaveTextContent('Record this meeting?')
    expect(region).toHaveTextContent('Pricing review')
    expect(region).toHaveTextContent('3 people')
    expect(screen.getByRole('button', { name: 'Join and record' })).toBeInTheDocument()
  })

  it('records after the consent reminder and opens the live page', async () => {
    const user = userEvent.setup()
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null)
    const { calls } = setup()
    await user.click(await screen.findByRole('button', { name: 'Record' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false) // nothing until consent
    await consent(user)
    expect(await screen.findByText(/live \/meetings\/m1\/live/)).toBeInTheDocument()
    const post = calls.find((c) => c.url === '/api/reminders/record')
    expect(post?.body).toEqual({ id: 'sync@1', join: false })
    expect(opened).not.toHaveBeenCalled()
  })

  it('join and record also opens the video link', async () => {
    const user = userEvent.setup()
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null)
    const { calls } = setup()
    await user.click(await screen.findByRole('button', { name: 'Join and record' }))
    await consent(user)
    await screen.findByText(/live \/meetings\/m1\/live/)
    expect(opened).toHaveBeenCalledWith('https://zoom.us/j/1', '_blank', 'noopener,noreferrer')
    expect(calls.find((c) => c.url === '/api/reminders/record')?.body).toEqual({
      id: 'sync@1',
      join: true,
    })
  })

  it('cancelling the consent records nothing', async () => {
    const user = userEvent.setup()
    const { calls } = setup()
    await user.click(await screen.findByRole('button', { name: 'Record' }))
    await user.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    expect(screen.getByRole('region', { name: 'Meeting starting' })).toBeInTheDocument()
  })

  it('passes a start problem on to the live page', async () => {
    const user = userEvent.setup()
    setup([REMINDER], { error: 'No microphone found.' })
    await user.click(await screen.findByRole('button', { name: 'Record' }))
    await consent(user)
    expect(await screen.findByText(/No microphone found\./)).toBeInTheDocument()
  })

  it('not this one dismisses it', async () => {
    const user = userEvent.setup()
    const { calls } = setup()
    await user.click(await screen.findByRole('button', { name: 'Not this one' }))
    const post = calls.find((c) => c.url === '/api/reminders/dismiss')
    expect(post?.body).toEqual({ id: 'sync@1' })
  })

  it('hides the join button without a link', async () => {
    setup([{ ...REMINDER, join_url: null, attendees: REMINDER.attendees.slice(0, 1) }])
    const region = await screen.findByRole('region', { name: 'Meeting starting' })
    expect(region).toHaveTextContent('1 person')
    expect(screen.queryByRole('button', { name: 'Join and record' })).not.toBeInTheDocument()
  })
})
