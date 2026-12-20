/** Upcoming meetings from the Mac's Calendar (M19). */

import { apiFetch } from './api'
import { formatTime } from './format'
import type { CalendarState, UpcomingList } from './types'

export const getCalendar = () => apiFetch<CalendarState>('/calendar')

/** Ask macOS for access (its own prompt appears once). */
export const requestCalendarAccess = () =>
  apiFetch<CalendarState>('/calendar/access', { method: 'POST' })

export const getUpcoming = () => apiFetch<UpcomingList>('/calendar/upcoming')

/** "10:00–10:30". */
export const timeRange = (start: string, end: string) => `${formatTime(start)}–${formatTime(end)}`
