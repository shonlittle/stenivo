import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { MAX_MAILTO, mailtoLink } from '../lib/followup'
import type { FollowupDraft, FollowupState } from '../lib/types'
import { mockApi } from '../test/api'
import { FollowupPanel } from './FollowupPanel'

function renderPanel(copy = vi.fn().mockResolvedValue(undefined)) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <FollowupPanel meetingId="m1" copy={copy} />
    </QueryClientProvider>,
  )
  return copy
}

const DRAFT: FollowupDraft = {
  subject: 'Follow-up: Client call',
  body: 'Hi all,\n- Dana sends the proposal (by Friday)',
  instruction: null,
  edited: false,
  unknown_names: [],
  model: 'demo',
  created_at: '2026-12-12T10:00:00Z',
  updated_at: '2026-12-12T10:00:00Z',
}

function state(overrides: Partial<FollowupState> = {}): FollowupState {
  return {
    meeting_id: 'm1',
    draft: null,
    busy: false,
    ready: true,
    reason: null,
    recipients: ['dana@example.com'],
    ...overrides,
  }
}

describe('FollowupPanel', () => {
  it('explains why it is not ready', async () => {
    mockApi({
      'GET /meetings/m1/followup': state({
        ready: false,
        reason: 'A follow-up can be written once the meeting has finished.',
      }),
    })
    renderPanel()
    expect(await screen.findByText(/once the meeting has finished/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /write follow-up/i })).not.toBeInTheDocument()
  })

  it('writes a draft with an instruction, then copies and links it to Mail', async () => {
    const { calls } = mockApi({
      'GET /meetings/m1/followup': state(),
      'POST /meetings/m1/followup': { ...DRAFT, instruction: 'more formal' },
    })
    const copy = renderPanel()
    await userEvent.type(
      await screen.findByRole('textbox', { name: 'Instruction (optional)' }),
      'more formal',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Write follow-up' }))
    const form = await screen.findByRole('form', { name: 'Follow-up draft' })
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      instruction: 'more formal',
      replace: false,
    })
    expect(within(form).getByLabelText('Subject')).toHaveValue('Follow-up: Client call')

    await userEvent.click(within(form).getByRole('button', { name: 'Copy' }))
    expect(copy).toHaveBeenCalledWith(`Subject: ${DRAFT.subject}\n\n${DRAFT.body}`)
    expect(await within(form).findByText('Copied')).toBeInTheDocument()

    const mail = within(form).getByRole('link', { name: 'Open in Mail' })
    expect(mail.getAttribute('href')).toBe(
      `mailto:dana%40example.com?subject=${encodeURIComponent(DRAFT.subject)}&body=${encodeURIComponent(DRAFT.body)}`,
    )
    expect(screen.getByRole('button', { name: 'Rewrite' })).toBeInTheDocument()
  })

  it('saves edits and asks before replacing an edited draft', async () => {
    let current: FollowupDraft = DRAFT
    const { calls } = mockApi({
      'GET /meetings/m1/followup': () => state({ draft: current }),
      'PUT /meetings/m1/followup': (init) => {
        const body = JSON.parse(String(init?.body)) as { subject: string; body: string }
        current = { ...current, ...body, edited: true, updated_at: '2026-12-12T10:05:00Z' }
        return current
      },
      'POST /meetings/m1/followup': () => {
        current = { ...DRAFT, body: 'New version', updated_at: '2026-12-12T10:06:00Z' }
        return current
      },
    })
    renderPanel()
    const form = await screen.findByRole('form', { name: 'Follow-up draft' })
    const save = within(form).getByRole('button', { name: 'Save changes' })
    expect(save).toBeDisabled()
    await userEvent.type(within(form).getByLabelText('Message'), '\nThanks!')
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(await screen.findByText(/Edited by you/)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Rewrite' }))
    const dialog = await screen.findByRole('dialog', { name: 'Replace your edited draft?' })
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Replace draft' }))
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
        instruction: null,
        replace: true,
      }),
    )
    expect(await screen.findByDisplayValue('New version')).toBeInTheDocument()
  })

  it('warns about names nobody in the meeting has', async () => {
    mockApi({
      'GET /meetings/m1/followup': state({ draft: { ...DRAFT, unknown_names: ['Eve'] } }),
    })
    renderPanel()
    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Check names: Eve isn't a participant or an owner in the notes.",
    )
  })

  it('offers only Copy when the draft is too long for a mail link', () => {
    expect(mailtoLink(['a@b.c'], 'Hi', 'x'.repeat(MAX_MAILTO))).toBeNull()
    expect(mailtoLink([], 'Hi', 'Body')).toBe('mailto:?subject=Hi&body=Body')
  })
})
