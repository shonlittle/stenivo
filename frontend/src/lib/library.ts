/** Asking across meetings (M12): conversations and their questions. */

import { apiFetch } from './api'
import type { LibraryMessage, ThreadFilters, ThreadSummary, ThreadView } from './types'

export const NO_FILTERS: ThreadFilters = { date_from: null, date_to: null, meeting_type: null }

export const listThreads = () => apiFetch<ThreadSummary[]>('/chat/threads')

export const createThread = (filters: ThreadFilters) =>
  apiFetch<ThreadView>('/chat/threads', { method: 'POST', body: JSON.stringify({ filters }) })

export const getThread = (id: string) => apiFetch<ThreadView>(`/chat/threads/${id}`)

export const patchThread = (id: string, patch: { title?: string; filters?: ThreadFilters }) =>
  apiFetch<ThreadSummary>(`/chat/threads/${id}`, { method: 'PATCH', body: JSON.stringify(patch) })

export const deleteThread = (id: string) =>
  apiFetch<undefined>(`/chat/threads/${id}`, { method: 'DELETE' })

/** Ask across meetings; resolves with the saved question and answer. */
export const askThread = (id: string, question: string) =>
  apiFetch<[LibraryMessage, LibraryMessage]>(`/chat/threads/${id}/messages`, {
    method: 'POST',
    body: JSON.stringify({ question }),
  })
