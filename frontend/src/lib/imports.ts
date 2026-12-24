/** Importing a recording made elsewhere (M24). */
import { apiFetch } from './api'
import type { ActiveImport, ImportRequest, MeetingDetail, UploadedFile } from './types'

/** The file goes as the raw body; its name in a header, which can't end up in a log. */
export const uploadRecording = (file: File, signal?: AbortSignal) =>
  apiFetch<UploadedFile>('/imports/file', {
    method: 'POST',
    body: file,
    headers: {
      'Content-Type': 'application/octet-stream',
      'X-File-Name': encodeURIComponent(file.name),
    },
    signal,
  })

export const discardUpload = (uploadId: string) =>
  apiFetch<undefined>(`/imports/file/${uploadId}`, { method: 'DELETE' })

export const createImport = (body: ImportRequest) =>
  apiFetch<MeetingDetail>('/imports', { method: 'POST', body: JSON.stringify(body) })

export const getActiveImport = () => apiFetch<ActiveImport | null>('/imports')

export const cancelImport = (meetingId: string) =>
  apiFetch<undefined>(`/meetings/${meetingId}/import`, { method: 'DELETE' })

export const retryImport = (meetingId: string) =>
  apiFetch<undefined>(`/meetings/${meetingId}/import/retry`, { method: 'POST' })

export const ACCEPT = '.m4a,.mp3,.wav,.aiff,.aif,.flac,.ogg,.opus,.mp4,.mov'

/** For <input type="datetime-local">: local time without seconds. */
export function toLocalInput(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  )
}

export function importPercent(position: number, duration: number): number {
  return duration > 0 ? Math.min(100, Math.floor((position / duration) * 100)) : 0
}

/** "about 4 min left"; nothing until there is an estimate. */
export function timeLeft(seconds: number | null): string {
  if (seconds === null) return ''
  if (seconds < 60) return 'less than a minute left'
  return `about ${Math.round(seconds / 60)} min left`
}
