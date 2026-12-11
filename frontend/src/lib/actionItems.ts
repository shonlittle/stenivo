/** Action items across meetings (M14). Edits reuse the notes route. */

import { apiFetch } from './api'
import { patchNote } from './meetings'
import type { ActionItem, ActionItemPage, ActionItemQuery, ActionStatus, DueGroup } from './types'

export function listActionItems(query: ActionItemQuery) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '' && value !== false) params.set(key, String(value))
  }
  return apiFetch<ActionItemPage>(`/action-items?${params.toString()}`)
}

export const getActionItemOwners = () => apiFetch<string[]>('/action-items/owners')

/** Ticking a grouped item ticks its repeats in older meetings too (D31). */
export async function setActionStatus(item: ActionItem, status: ActionStatus) {
  const targets = [
    { meeting: item.meeting.id, note: item.id },
    ...item.repeats.map((r) => ({ meeting: r.meeting.id, note: r.note_id })),
  ]
  await Promise.all(targets.map((t) => patchNote(t.meeting, t.note, { status })))
}

export const DUE_GROUPS: [DueGroup, string][] = [
  ['overdue', 'Overdue'],
  ['this_week', 'This week'],
  ['later', 'Later'],
  ['no_date', 'No date'],
]

/** "Fri 11 Dec" for a YYYY-MM-DD day, in the user's locale. */
export function formatDay(day: string): string {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1).toLocaleDateString(undefined, {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  })
}
