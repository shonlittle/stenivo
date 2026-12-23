import { apiFetch, apiResponse, sessionToken } from './api'
import type {
  AudioAppsView,
  ChatMessage,
  ChatView,
  DeviceList,
  ExportFormat,
  MeetingCreate,
  MeetingDetail,
  MeetingList,
  MeetingQuery,
  ModelStatus,
  NoteItem,
  NotePatch,
  NotesStatus,
  NotesView,
  ParticipantEdit,
  SessionAction,
  SessionSnapshot,
  Speaker,
  StartRequest,
  TranscriptPage,
} from './types'

const json = (body: unknown): RequestInit => ({ method: 'POST', body: JSON.stringify(body) })

export const createMeeting = (body: MeetingCreate) =>
  apiFetch<MeetingDetail>('/meetings', json(body))

export const getMeeting = (id: string) => apiFetch<MeetingDetail>(`/meetings/${id}`)

export const renameMeeting = (id: string, title: string) =>
  apiFetch<MeetingDetail>(`/meetings/${id}`, { method: 'PATCH', body: JSON.stringify({ title }) })

/** Meeting history: search, filter, sort and page. Empty values are left out. */
export function listMeetings(query: MeetingQuery) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  return apiFetch<MeetingList>(`/meetings?${params.toString()}`)
}

export const deleteMeeting = (id: string) =>
  apiFetch<undefined>(`/meetings/${id}`, { method: 'DELETE' })

export const updateParticipants = (id: string, participants: ParticipantEdit[]) =>
  apiFetch<MeetingDetail>(`/meetings/${id}`, {
    method: 'PATCH',
    body: JSON.stringify({ participants }),
  })

export const getSpeakers = (id: string) => apiFetch<Speaker[]>(`/meetings/${id}/speakers`)

export const setSpeaker = (
  id: string,
  speaker: Pick<Speaker, 'source' | 'speaker_label' | 'participant_id'>,
) =>
  apiFetch<Speaker[]>(`/meetings/${id}/speakers`, {
    method: 'PUT',
    body: JSON.stringify({ assignments: [speaker] }),
  })

/** Two labels are the same person: ``from``'s lines become ``into``'s. */
export const mergeSpeakers = (
  id: string,
  merge: { source: Speaker['source']; from_label: string; into_label: string },
) => apiFetch<Speaker[]>(`/meetings/${id}/speakers/merge`, json(merge))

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

/** The meeting hasn't ended: keep recording, and with `stopAsking` don't ask again. */
export const keepRecording = (id: string, stopAsking = false) =>
  apiFetch<SessionSnapshot>(`/meetings/${id}/session/keep`, json({ stop_asking: stopAsking }))

export const getActiveSession = () => apiFetch<{ meeting_id: string | null }>('/session')

export const getDevices = (refresh = false) =>
  apiFetch<DeviceList>(`/devices${refresh ? '?refresh=true' : ''}`)

/** Apps whose sound can be recorded alone with "This Mac". */
export const getAudioApps = () => apiFetch<AudioAppsView>('/devices/audio-apps')

/** Stop recording only one app's sound; the recording goes on. */
export const recordEverything = (id: string) =>
  apiFetch<SessionSnapshot>(`/meetings/${id}/session/record-everything`, json({}))

export const getModelStatus = () => apiFetch<ModelStatus>('/transcription')

export const prepareModel = () => apiFetch<ModelStatus>('/transcription/prepare', json({}))

export const getVoiceModelStatus = () => apiFetch<ModelStatus>('/transcription/voices')

export const prepareVoiceModel = () =>
  apiFetch<ModelStatus>('/transcription/voices/prepare', json({}))

export const getChat = (id: string) => apiFetch<ChatView>(`/meetings/${id}/chat`)

/** Ask a question about the meeting; resolves with the saved question and answer. */
export const askChat = (id: string, question: string) =>
  apiFetch<[ChatMessage, ChatMessage]>(`/meetings/${id}/chat`, json({ question }))

export const clearChat = (id: string) =>
  apiFetch<undefined>(`/meetings/${id}/chat`, { method: 'DELETE' })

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
