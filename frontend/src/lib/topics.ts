/** Recurring topics (M18): the Topics page, a topic's page and a meeting's topics. */

import { apiFetch } from './api'
import type { BackfillStatus, MeetingTopics, TopicDetail, TopicList } from './types'

export const listTopics = (minMeetings: number) =>
  apiFetch<TopicList>(`/topics?min_meetings=${minMeetings}`)

export const getTopic = (id: number) => apiFetch<TopicDetail>(`/topics/${id}`)

export const updateTopic = (id: number, change: { name?: string; description?: string }) =>
  apiFetch<TopicDetail>(`/topics/${id}`, { method: 'PATCH', body: JSON.stringify(change) })

export const mergeTopic = (id: number, intoId: number) =>
  apiFetch<TopicDetail>(`/topics/${id}/merge`, {
    method: 'POST',
    body: JSON.stringify({ into_id: intoId }),
  })

export const deleteTopic = (id: number) =>
  apiFetch<undefined>(`/topics/${id}`, { method: 'DELETE' })

export const getMeetingTopics = (meetingId: string) =>
  apiFetch<MeetingTopics>(`/meetings/${meetingId}/topics`)

export const setMeetingTopics = (meetingId: string, topicIds: number[], newNames: string[] = []) =>
  apiFetch<MeetingTopics>(`/meetings/${meetingId}/topics`, {
    method: 'PUT',
    body: JSON.stringify({ topic_ids: topicIds, new_names: newNames }),
  })

export const scanMeetingTopics = (meetingId: string) =>
  apiFetch<MeetingTopics>(`/meetings/${meetingId}/topics/scan`, { method: 'POST' })

export const startBackfill = () => apiFetch<BackfillStatus>('/topics/backfill', { method: 'POST' })

export const stopBackfill = () => apiFetch<BackfillStatus>('/topics/backfill', { method: 'DELETE' })

/** Why a scan failed, in words (the API stores only a short code). */
export function scanError(code: string | null): string {
  switch (code) {
    case 'auth':
      return 'the API key was rejected'
    case 'rate_limited':
      return "Anthropic's rate limit was reached"
    case 'unavailable':
      return "Anthropic couldn't be reached"
    case 'bad_output':
      return "the answer couldn't be read"
    case 'bad_request':
      return 'Anthropic rejected the request'
    default:
      return 'something went wrong'
  }
}
