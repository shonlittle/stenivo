/** Display helpers for dates, durations and statuses. */

import type { MeetingStatus } from './types'

export function formatDuration(ms: number): string {
  const minutes = Math.round(ms / 60_000)
  if (minutes < 1) return ms > 0 ? '<1 min' : '—'
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest ? `${hours} h ${rest} min` : `${hours} h`
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
}

export const STATUS_LABELS: Record<MeetingStatus, string> = {
  draft: 'Not started',
  recording: 'Recording',
  paused: 'Paused',
  finalizing: 'Writing summary',
  completed: 'Completed',
  needs_attention: 'Needs attention',
  interrupted: 'Interrupted',
  importing: 'Importing',
}

/** Live meetings open on the live screen; everything else on the detail screen. */
export function meetingPath(id: string, status: MeetingStatus): string {
  return status === 'recording' || status === 'paused' ? `/meetings/${id}/live` : `/meetings/${id}`
}
