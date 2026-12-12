/** Follow-up drafts (M15). Stenivo never sends: Copy or Open in Mail only (D35). */

import { apiFetch } from './api'
import type { FollowupDraft, FollowupState } from './types'

const path = (meetingId: string) => `/meetings/${meetingId}/followup`

export const getFollowup = (meetingId: string) => apiFetch<FollowupState>(path(meetingId))

export const writeFollowup = (meetingId: string, instruction: string, replace = false) =>
  apiFetch<FollowupDraft>(path(meetingId), {
    method: 'POST',
    body: JSON.stringify({ instruction: instruction.trim() || null, replace }),
  })

export const saveFollowup = (meetingId: string, subject: string, body: string) =>
  apiFetch<FollowupDraft>(path(meetingId), {
    method: 'PUT',
    body: JSON.stringify({ subject, body }),
  })

export const discardFollowup = (meetingId: string) =>
  apiFetch<undefined>(path(meetingId), { method: 'DELETE' })

/** Longer links are cut off or refused by some mail apps: then only Copy works. */
export const MAX_MAILTO = 6000

/** A mailto: link with the participants as recipients, or null when too long. */
export function mailtoLink(recipients: string[], subject: string, body: string): string | null {
  const to = recipients.map(encodeURIComponent).join(',')
  const link = `mailto:${to}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
  return link.length > MAX_MAILTO ? null : link
}
