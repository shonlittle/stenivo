import { apiFetch, apiResponse, sessionToken } from './api'
import type {
  DeviceList,
  ExportFormat,
  MeetingCreate,
  MeetingDetail,
  ModelStatus,
  NoteItem,
  NotePatch,
  NotesStatus,
  NotesView,
  SessionAction,
  SessionSnapshot,
  StartRequest,
  TranscriptPage,
} from './types'

const json = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })

export const createMeeting = (body: MeetingCreate) =>
  apiFetch<MeetingDetail>('/meetings', json(body))

export const getMeeting = (id: string) => apiFetch<MeetingDetail>(`/meetings/${id}`)

export const renameMeeting = (id: string, title: string) =>
  apiFetch<MeetingDetail>(`/meetings/${id}`, { method: 'PATCH', body: JSON.stringify({ title }) })

export const saveManualNotes = (id: string, body_md: string) =>
  apiFetch<{ updated_at: string }>(`/meetings/${id}/manual-notes`, {
    method: 'PUT',
    body: JSON.stringify({ body_md }),
  })

export async function getTranscriptAfter(id: string, afterId: number): Promise<TranscriptPage> {
  const items: TranscriptPage['items'] = []
  let cursor = afterId
  for (;;) {
    const page = await apiFetch<TranscriptPage>(
      `/meetings/${id}/transcript?after_id=${cursor}&limit=1000`,
    )
    items.push(...page.items)
    if (page.next_after_id === null) return { items, next_after_id: null }
    cursor = page.next_after_id
  }
}

export const getSession = (id: string) => apiFetch<SessionSnapshot>(`/meetings/${id}/session`)

export const sessionAction = (id: string, action: SessionAction, body?: StartRequest) =>
  apiFetch<SessionSnapshot>(`/meetings/${id}/session/${action}`, json(body ?? {}))

export const getActiveSession = () => apiFetch<{ meeting_id: string | null }>('/session')

export const getDevices = (refresh = false) =>
  apiFetch<DeviceList>(`/devices${refresh ? '?refresh=true' : ''}`)

export const getModelStatus = () => apiFetch<ModelStatus>('/transcription')

export const prepareModel = () => apiFetch<ModelStatus>('/transcription/prepare', json({}))

export const getNotes = (id: string) => apiFetch<NotesView>(`/meetings/${id}/notes`)

export const refreshNotes = (id: string) =>
  apiFetch<NotesStatus>(`/meetings/${id}/notes/refresh`, json({}))

export const patchNote = (id: string, noteId: number, patch: NotePatch) =>
  apiFetch<NoteItem>(`/meetings/${id}/notes/${noteId}`, {
    method: 'PATCH',
    body: JSON.stringify(patch),
  })

export const deleteNote = (id: string, noteId: number) =>
  apiFetch<undefined>(`/meetings/${id}/notes/${noteId}`, { method: 'DELETE' })

export interface ExportFile {
  filename: string
  blob: Blob
}

/** The meeting as a file; the server names it (date and title). */
export async function getExport(id: string, format: ExportFormat): Promise<ExportFile> {
  const response = await apiResponse(`/meetings/${id}/export?format=${format}`)
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? `meeting.${format}`
  return { filename, blob: await response.blob() }
}

/** Summary, notes and action items as Markdown (no transcript), for the clipboard. */
export async function getSummaryMarkdown(id: string): Promise<string> {
  const response = await apiResponse(`/meetings/${id}/export?format=md&summary_only=true`)
  return response.text()
}

/** WebSocket for a meeting's live events; the token travels as a subprotocol. */
export function openMeetingSocket(id: string): WebSocket {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  const url = `${scheme}://${window.location.host}/api/meetings/${id}/events`
  return new WebSocket(url, ['stenivo', sessionToken() ?? ''])
}
