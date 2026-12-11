import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { NoteItem, NotesView } from '../lib/types'
import { AiNotesPanel } from './AiNotesPanel'

function note(overrides: Partial<NoteItem>): NoteItem {
  return {
    id: 1,
    kind: 'decision',
    text: 'Ship the beta on Friday',
    origin: 'ai',
    status: null,
    owner: null,
    due_text: null,
    due_date: null,
    resolution: null,
    locked: false,
    deleted: false,
    evidence: [10],
    revision: 1,
    ...overrides,
  }
}

function view(items: NoteItem[], overrides: Partial<NotesView> = {}): NotesView {
  return {
    meeting_id: 'm',
    items,
    rolling_summary: 'We planned the beta.',
    revision: 1,
    status: { state: 'idle', message: null, last_run_at: null },
    usage: {
      calls: 3,
      failed_calls: 0,
      input_tokens: 12_000,
      output_tokens: 900,
      cache_read_tokens: 8000,
      last_call_input_tokens: 4000,
      last_call_output_tokens: 300,
    },
    final_summary: null,
    ...overrides,
  }
}

function renderPanel(
  notes: NotesView | null,
  extra: Partial<Parameters<typeof AiNotesPanel>[0]> = {},
) {
  const spies = {
    onJump: vi.fn(),
    onRefresh: vi.fn(),
    onPatch: vi.fn().mockResolvedValue(undefined),
    onDelete: vi.fn().mockResolvedValue(undefined),
  }
  render(
    <AiNotesPanel
      notes={notes}
      status={notes?.status ?? null}
      live
      segmentStart={(id: number) => (id === 10 ? 65_000 : undefined)}
      {...spies}
      {...extra}
    />,
  )
  return spies
}

describe('AiNotesPanel', () => {
  it("shows the date read from an action item's due text", () => {
    renderPanel(
      view([
        note({
          id: 4,
          kind: 'action_item',
          text: 'Send the deck',
          status: 'open',
          due_text: 'by Friday',
          due_date: '2026-12-11',
        }),
      ]),
    )
    const item = screen.getByText('Send the deck').closest('[data-testid="note"]') as HTMLElement
    expect(within(item).getByText('by Friday')).toBeInTheDocument()
    expect(within(item).getByText(/^Due .*11/)).toBeInTheDocument()
  })

  it('groups notes by section with summary, owners and usage', () => {
    renderPanel(
      view([
        note({ id: 1 }),
        note({
          id: 2,
          kind: 'action_item',
          text: 'Update pricing page',
          status: 'open',
          owner: 'Dana',
          due_text: 'by Friday',
          evidence: [10, 11, 12, 13, 14, 15],
        }),
      ]),
    )
    expect(screen.getByText('We planned the beta.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Decisions' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Action items' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Risks and concerns' })).not.toBeInTheDocument()
    expect(screen.getByText('Dana')).toBeInTheDocument()
    expect(screen.getByText('by Friday')).toBeInTheDocument()
    expect(screen.getByText('+2')).toBeInTheDocument() // only 4 evidence chips shown
    expect(
      screen.getByText(/3 AI calls · 12k in \/ 900 out tokens · 8,000 cached/),
    ).toBeInTheDocument()
  })

  it('jumps to the evidence in the transcript', async () => {
    const props = renderPanel(view([note({ evidence: [10, 99] })]))
    await userEvent.click(screen.getByRole('button', { name: 'Show source at 01:05' }))
    await userEvent.click(screen.getByRole('button', { name: 'Show source at #99' }))
    expect(props.onJump.mock.calls).toEqual([[10], [99]])
  })

  it('edits inline, toggles done and deletes', async () => {
    const props = renderPanel(
      view([note({ id: 4, kind: 'action_item', text: 'Send contract', status: 'open' })]),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Send contract' }))
    const input = screen.getByLabelText('Edit note')
    await userEvent.clear(input)
    await userEvent.type(input, 'Send the signed contract{Enter}')
    expect(props.onPatch).toHaveBeenCalledWith(4, { text: 'Send the signed contract' })

    await userEvent.click(screen.getByLabelText('Mark "Send contract" done'))
    expect(props.onPatch).toHaveBeenCalledWith(4, { status: 'done' })

    await userEvent.click(screen.getByRole('button', { name: 'Delete note "Send contract"' }))
    expect(props.onDelete).toHaveBeenCalledWith(4)
  })

  it('escape cancels an edit without saving', async () => {
    const props = renderPanel(view([note({})]))
    await userEvent.click(screen.getByRole('button', { name: 'Ship the beta on Friday' }))
    await userEvent.type(screen.getByLabelText('Edit note'), ' maybe{Escape}')
    expect(props.onPatch).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Ship the beta on Friday' })).toBeInTheDocument()
  })

  it('shows a non-blocking banner when notes fail or are off', () => {
    renderPanel(view([note({ locked: true })]), {
      status: {
        state: 'error',
        message: "Can't reach Anthropic; notes will retry.",
        last_run_at: null,
      },
    })
    const banner = screen.getByRole('status')
    expect(banner).toHaveTextContent("Can't reach Anthropic")
    expect(banner).toHaveTextContent('Recording and transcription continue.')
    expect(screen.getByText('· edited')).toBeInTheDocument()
    // Notes already written stay visible.
    expect(screen.getByText('Ship the beta on Friday')).toBeInTheDocument()
  })

  it('refreshes on demand but not while a pass is running', async () => {
    const props = renderPanel(view([]))
    await userEvent.click(screen.getByRole('button', { name: /refresh notes/i }))
    expect(props.onRefresh).toHaveBeenCalledOnce()
    expect(screen.getByText(/appear after a few minutes/)).toBeInTheDocument()
  })

  it('disables refresh while updating', () => {
    renderPanel(view([]), { status: { state: 'running', message: null, last_run_at: null } })
    const header = screen.getByText('Updating notes…').parentElement as HTMLElement
    expect(within(header).getByRole('button', { name: /refresh notes/i })).toBeDisabled()
  })

  it('shows the final summary and unresolved questions first once the meeting ended', () => {
    renderPanel(
      view(
        [
          note({ id: 1, kind: 'open_question', text: 'Budget?', resolution: 'Approved' }),
          note({ id: 2, kind: 'open_question', text: 'Who owns support?' }),
        ],
        {
          final_summary: {
            text: 'We agreed on Friday.\n\nBudget is approved.',
            created_at: '2026-12-03T17:00:00Z',
            model: 'claude-opus-5-5',
          },
        },
      ),
      { live: false },
    )
    const summary = screen.getByRole('region', { name: 'Summary' })
    expect(within(summary).getAllByText(/./, { selector: 'p' })).toHaveLength(2)
    expect(screen.queryByText('Summary so far')).not.toBeInTheDocument()
    expect(screen.getByText('Final notes')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /refresh notes/i })).not.toBeInTheDocument()
    expect(screen.getByText('· 1 unresolved')).toBeInTheDocument()
    const texts = screen.getAllByTestId('note').map((n) => n.textContent ?? '')
    expect(texts[0]).toContain('Who owns support?')
    expect(texts[1]).toContain('Answered: Approved')
  })

  it("uses the meeting template's headings and order", () => {
    renderPanel(
      view([
        note({ id: 1, kind: 'risk', text: 'Little Kubernetes experience' }),
        note({ id: 2, kind: 'discussion_point', text: 'Led the payments migration' }),
        note({ id: 3, kind: 'decision', text: 'A note the user added', origin: 'user' }),
      ]),
      {
        sections: [
          { kind: 'discussion_point', title: 'Strengths shown', guidance: '' },
          { kind: 'risk', title: 'Concerns', guidance: '' },
        ],
      },
    )
    const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
    expect(headings).toEqual(['Summary so far', 'Strengths shown', 'Concerns', 'Decisions'])
  })
})
