/** Prep briefs (M16): related meetings, what is still open, and a written brief. */

import { apiFetch } from './api'
import type { PrepState } from './types'

const path = (meetingId: string) => `/meetings/${meetingId}/prep`

export const getPrep = (meetingId: string) => apiFetch<PrepState>(path(meetingId))

export const writePrep = (meetingId: string) =>
  apiFetch<PrepState>(path(meetingId), { method: 'POST' })

export const discardPrep = (meetingId: string) =>
  apiFetch<undefined>(path(meetingId), { method: 'DELETE' })

export const setRelatedExcluded = (meetingId: string, relatedId: string, excluded: boolean) =>
  apiFetch<PrepState>(`${path(meetingId)}/related`, {
    method: 'PATCH',
    body: JSON.stringify({ meeting_id: relatedId, excluded }),
  })
