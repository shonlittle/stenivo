/** Start reminders from the calendar (M20). */

import { apiFetch } from './api'
import type { RecordResult, ReminderList } from './types'

export const getReminders = () => apiFetch<ReminderList>('/reminders')

/** Make the meeting from the event (or start its saved draft) and record it. */
export const recordReminder = (id: string, join: boolean) =>
  apiFetch<RecordResult>('/reminders/record', {
    method: 'POST',
    body: JSON.stringify({ id, join }),
  })

/** Ids go in the body: calendar ids can contain "/". */
export const dismissReminder = (id: string) =>
  apiFetch<void>('/reminders/dismiss', { method: 'POST', body: JSON.stringify({ id }) })
