/** Shapes of the backend API (mirrors the Pydantic models). */

export type MeetingStatus =
  'draft' | 'recording' | 'paused' | 'finalizing' | 'completed' | 'needs_attention' | 'interrupted'

export type RecordingMode = 'virtual' | 'in_person' | 'system_only'
export type SessionAction = 'start' | 'pause' | 'resume' | 'stop' | 'finish'
export type SourceName = 'mic' | 'system'

export const MEETING_TYPES = [
  ['general', 'General meeting'],
  ['technical', 'Technical discussion'],
  ['client_discovery', 'Client discovery'],
  ['job_interview', 'Job interview'],
  ['recruiter_call', 'Recruiter call'],
  ['one_on_one', 'One-on-one'],
  ['brainstorming', 'Brainstorming'],
  ['standup', 'Stand-up'],
  ['presentation', 'Presentation or lecture'],
  ['personal', 'Personal meeting'],
  ['custom', 'Custom'],
] as const

export type MeetingType = (typeof MEETING_TYPES)[number][0]

export interface Participant {
  id: number
  display_name: string
  email: string | null
  role: string | null
}

export interface MeetingDetail {
  id: string
  title: string
  meeting_type: MeetingType
  mode: RecordingMode
  status: MeetingStatus
  template_id: string | null
  created_at: string
  started_at: string | null
  ended_at: string | null
  duration_ms: number
  participants: Participant[]
  manual_notes: string
  transcription_provider: string | null
  used_external_processing: boolean
  counts: { transcript_segments: number; notes: number; action_items: number }
}

export interface MeetingCreate {
  title?: string
  meeting_type: MeetingType
  mode: RecordingMode
  participants: { display_name: string }[]
}

export interface DeviceInfo {
  index: number
  name: string
  input_channels: number
  is_default: boolean
  suggested_for_system: boolean
}

export interface DeviceList {
  devices: DeviceInfo[]
  default_mic: string | null
  suggested_system: string | null
}

export interface SourceView {
  source: SourceName
  state: string
  device_name: string | null
  warnings: { code: string; message: string }[]
}

export interface SessionSnapshot {
  meeting_id: string
  status: MeetingStatus
  mode: RecordingMode
  live: boolean
  elapsed_ms: number
  allowed_actions: SessionAction[]
  sources: SourceView[]
  transcription: {
    provider: string | null
    is_local: boolean
    state: 'ok' | 'degraded' | 'idle'
    message: string | null
  } | null
  seq: number
}

export interface TranscriptSegment {
  id: number
  source: SourceName
  speaker_label: string
  start_ms: number
  end_ms: number
  text: string
  edited: boolean
}

export interface TranscriptPage {
  items: TranscriptSegment[]
  next_after_id: number | null
}

export interface ModelStatus {
  provider: string
  is_local: boolean
  model: string
  state: 'missing' | 'downloaded' | 'downloading' | 'loading' | 'ready' | 'error'
  message: string | null
}

export interface StartRequest {
  mic_device?: string
  system_device?: string
}
