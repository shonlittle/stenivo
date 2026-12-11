import { apiFetch } from './api'
import type { MeetingType, NoteKind, Template, TemplatePatch, TemplateSection } from './types'

export const getTemplates = () => apiFetch<Template[]>('/templates')

/** The template a meeting's notes use (its frozen copy once recording started). */
export const getMeetingTemplate = (meetingId: string) =>
  apiFetch<Template>(`/meetings/${meetingId}/template`)

/** Custom templates are made by duplicating any template. */
export const duplicateTemplate = (fromId: string, name?: string) =>
  apiFetch<Template>('/templates', {
    method: 'POST',
    body: JSON.stringify({ from_id: fromId, ...(name ? { name } : {}) }),
  })

export const updateTemplate = (id: string, patch: TemplatePatch) =>
  apiFetch<Template>(`/templates/${id}`, { method: 'PATCH', body: JSON.stringify(patch) })

export const deleteTemplate = (id: string) =>
  apiFetch<undefined>(`/templates/${id}`, { method: 'DELETE' })

/**
 * The template a new meeting of this type gets (mirrors the backend, D27): each
 * type has a built-in with the same id; General and Custom use the default.
 */
export function templateForType(type: MeetingType, defaultId: string): string {
  return type === 'general' || type === 'custom' ? defaultId : type
}

export const NOTE_KINDS: [NoteKind, string][] = [
  ['discussion_point', 'Discussion point'],
  ['decision', 'Decision'],
  ['action_item', 'Action item'],
  ['open_question', 'Open question'],
  ['risk', 'Risk'],
  ['follow_up', 'Follow-up'],
]

/** Section order and titles of the General template, used until a meeting's loads. */
export const GENERAL_SECTIONS: TemplateSection[] = [
  { kind: 'discussion_point', title: 'Key discussion points', guidance: '' },
  { kind: 'decision', title: 'Decisions', guidance: '' },
  { kind: 'action_item', title: 'Action items', guidance: '' },
  { kind: 'open_question', title: 'Open questions', guidance: '' },
  { kind: 'risk', title: 'Risks and concerns', guidance: '' },
  { kind: 'follow_up', title: 'Follow-up items', guidance: '' },
]

export const LIMITS = {
  sections: 8,
  title: 80,
  guidance: 500,
  summary: 1000,
  name: 120,
  description: 500,
}
