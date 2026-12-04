import { apiFetch } from './api'
import type {
  CredentialStatus,
  RetentionPreview,
  RetentionStatus,
  SettingsView,
  Template,
  UserSettings,
} from './types'

export const getSettings = () => apiFetch<SettingsView>('/settings')

/** Partial update; ``null`` resets a field to its default. */
export const patchSettings = (patch: Partial<Record<keyof UserSettings, unknown>>) =>
  apiFetch<SettingsView>('/settings', { method: 'PATCH', body: JSON.stringify(patch) })

export const getCredentials = () => apiFetch<CredentialStatus[]>('/settings/credentials')

/** Write-only: the key goes to the Keychain and is never sent back. */
export const saveCredential = (provider: string, apiKey: string) =>
  apiFetch<undefined>(`/settings/credentials/${provider}`, {
    method: 'PUT',
    body: JSON.stringify({ api_key: apiKey }),
  })

export const removeCredential = (provider: string) =>
  apiFetch<undefined>(`/settings/credentials/${provider}`, { method: 'DELETE' })

export const getRetention = () => apiFetch<RetentionStatus>('/retention')

export function previewRetention(audioDays: number | null, meetingDays: number | null) {
  const params = new URLSearchParams()
  if (audioDays !== null) params.set('audio_retention_days', String(audioDays))
  if (meetingDays !== null) params.set('meeting_retention_days', String(meetingDays))
  return apiFetch<RetentionPreview>(`/retention/preview?${params.toString()}`)
}

export const runRetention = () =>
  apiFetch<RetentionStatus>('/retention/run', { method: 'POST', body: '{}' })

export const getTemplates = () => apiFetch<Template[]>('/templates')
