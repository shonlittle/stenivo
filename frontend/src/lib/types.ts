/** Shapes of the backend API (mirrors the Pydantic models). */

import type { ThemePreference } from './theme'

export type MeetingStatus =
  | 'draft'
  | 'recording'
  | 'paused'
  | 'finalizing'
  | 'completed'
  | 'needs_attention'
  | 'interrupted'
  | 'importing'

export type RecordingMode = 'virtual' | 'in_person' | 'system_only' | 'imported'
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
  /** Of the frozen copy once recording started, else of the current template. */
  template_name: string
  /** Recording started: the notes keep the template they started with. */
  template_locked: boolean
  language: string
  created_at: string
  started_at: string | null
  ended_at: string | null
  duration_ms: number
  participants: Participant[]
  manual_notes: string
  transcription_provider: string | null
  llm_provider: string | null
  used_external_processing: boolean
  /** How recording ended: "auto" when nobody answered "has the meeting ended?" (M17). */
  stop_reason?: 'user' | 'auto' | null
  last_speech_at?: string | null
  /** M19: the calendar event it was made from. */
  calendar_event_id?: string | null
  scheduled_start?: string | null
  scheduled_end?: string | null
  join_url?: string | null
  counts: { transcript_segments: number; notes: number; action_items: number }
}

export interface MeetingCreate {
  title?: string
  meeting_type: MeetingType
  mode: RecordingMode
  /** Omitted: the type's built-in template (or the default for General/Custom). */
  template_id?: string
  participants: { display_name: string; email?: string }[]
  /** The calendar event picked on New meeting (M19). */
  event?: CalendarLink
}

// --- Upcoming meetings from the calendar (M19) ---------------------------------

export type CalendarAccess = 'not_asked' | 'granted' | 'denied' | 'restricted' | 'unavailable'

export interface CalendarInfo {
  id: string
  title: string
  color: string | null
  account: string | null
}

export interface CalendarState {
  enabled: boolean
  status: CalendarAccess
  /** Empty unless access is granted. */
  calendars: CalendarInfo[]
  /** Empty = every calendar. */
  selected_ids: string[]
}

export interface Attendee {
  name: string
  email: string | null
  me: boolean
}

export interface UpcomingEvent {
  id: string
  calendar_id: string
  title: string
  start: string
  end: string
  day: 'now' | 'today' | 'tomorrow'
  attendees: Attendee[]
  join_url: string | null
}

export interface UpcomingList {
  events: UpcomingEvent[]
  /** Set when the calendar wasn't read. */
  reason: 'off' | 'not_asked' | 'denied' | 'restricted' | 'unavailable' | 'error' | null
}

// --- Start reminders from the calendar (M20) ----------------------------------

export interface Reminder {
  /** The event occurrence. */
  id: string
  calendar_id: string
  title: string
  start: string
  end: string
  attendees: Attendee[]
  join_url: string | null
  /** A meeting saved for later from this event: the one that starts. */
  draft_id: string | null
}

export interface ReminderList {
  reminders: Reminder[]
}

export interface RecordResult {
  meeting_id: string
  join_url: string | null
  /** The meeting exists but didn't start. */
  error: string | null
}

export interface CalendarLink {
  event_id: string
  start: string
  end: string
  join_url?: string | null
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
  /** "This Mac" when call audio can be recorded without BlackHole (macOS 14.4+). */
  system_tap?: string | null
}

/** An app whose sound "This Mac" can record on its own (M23). */
export interface AudioApp {
  bundle_id: string
  name: string
}

export interface AudioAppsView {
  /** Running apps that use audio, those using the microphone first. */
  apps: (AudioApp & { uses_microphone: boolean; playing: boolean })[]
  error: string | null
}

export interface SourceView {
  source: SourceName
  state: string
  device_name: string | null
  /** The only app recorded, by name (M23). */
  app?: string | null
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
  /** Why post-meeting processing needs attention (status needs_attention). */
  attention?: string | null
  /** Stenivo is asking whether the meeting has ended (M17). */
  end_check?: EndCheck | null
  /** This recording asks when the meeting seems over. */
  end_detection?: boolean
  /** How far the import is (status importing, M24). */
  importing?: ImportView | null
  seq: number
}

export interface ImportView {
  /** waiting: a meeting is being recorded, which comes first. */
  state: 'running' | 'waiting' | 'failed'
  position_ms: number
  duration_ms: number
  seconds_left: number | null
  message: string | null
}

export interface ActiveImport {
  meeting_id: string
  progress: ImportView
}

/** A file received and checked, not yet a meeting. */
export interface UploadedFile {
  upload_id: string
  title: string
  recorded_at: string | null
  duration_ms: number
  notice: string | null
}

export interface ImportRequest {
  upload_id: string
  title: string
  recorded_at: string
  meeting_type: MeetingType
  participants: { display_name: string }[]
  expected_speakers?: number
}

export interface EndCheck {
  reason: 'silence' | 'farewell'
  /** Until the recording stops by itself, when the check arrived. */
  seconds_left: number
  /** Since anyone last spoke. */
  silent_seconds: number
}

export interface TranscriptSegment {
  id: number
  source: SourceName
  speaker_label: string
  start_ms: number
  end_ms: number
  text: string
  edited: boolean
  /** The participant the user matched to this speaker label, if any. */
  speaker_name?: string | null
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
  /** "This Mac" only: a bundle ID, '' = everything, left out = last time's choice. */
  system_app?: string
  /** In person: how many people will talk, if the user says (helps tell voices apart). */
  expected_speakers?: number
}

export type NoteKind =
  'discussion_point' | 'decision' | 'action_item' | 'open_question' | 'risk' | 'follow_up'

export type ActionStatus = 'open' | 'done' | 'cancelled'

export interface NoteItem {
  id: number
  kind: NoteKind
  text: string
  origin: 'ai' | 'user'
  status: ActionStatus | null
  owner: string | null
  due_text: string | null
  /** YYYY-MM-DD, read from due_text or set by the user. */
  due_date: string | null
  resolution: string | null
  locked: boolean
  deleted: boolean
  evidence: number[]
  revision: number
}

export interface NotesStatus {
  state: 'idle' | 'waiting' | 'running' | 'error' | 'disabled'
  message: string | null
  last_run_at: string | null
}

export interface NotesUsage {
  calls: number
  failed_calls: number
  input_tokens: number
  output_tokens: number
  cache_read_tokens: number
  last_call_input_tokens: number
  last_call_output_tokens: number
}

export interface FinalSummary {
  text: string
  created_at: string
  model: string | null
}

export interface NotesView {
  meeting_id: string
  items: NoteItem[]
  rolling_summary: string
  revision: number
  status: NotesStatus
  usage: NotesUsage
  /** Written once the meeting has ended (post-meeting processing). */
  final_summary: FinalSummary | null
}

export interface ChatMessage {
  id: number
  role: 'user' | 'assistant'
  text: string
  /** Transcript segment ids the answer is based on. */
  evidence: number[]
  /** The meeting doesn't answer the question. */
  not_in_meeting: boolean
  /** The start of a very long transcript was left out. */
  partial: boolean
  created_at: string
}

export interface ChatView {
  meeting_id: string
  messages: ChatMessage[]
  /** A question is being answered right now. */
  busy: boolean
}

/** Which finished meetings a conversation searches; days are local YYYY-MM-DD. */
export interface ThreadFilters {
  date_from: string | null
  date_to: string | null
  meeting_type: MeetingType | null
}

export interface ThreadSummary {
  id: string
  title: string
  filters: ThreadFilters
  created_at: string
  updated_at: string
}

export interface LibraryCitation {
  meeting_id: string
  segment_id: number
  start_ms: number
}

export interface LibrarySource {
  meeting_id: string
  title: string
  date: string
}

export interface LibraryMessage {
  id: number
  role: 'user' | 'assistant'
  text: string
  citations: LibraryCitation[]
  /** Cited meetings, in the order they were first cited. */
  sources: LibrarySource[]
  /** No meeting answers the question. */
  not_found: boolean
  /** More meetings matched than could be read. */
  partial: boolean
  /** A cited meeting was deleted since. */
  sources_deleted: boolean
  created_at: string
}

export interface ThreadView {
  thread: ThreadSummary
  messages: LibraryMessage[]
  busy: boolean
}

export type ExportFormat = 'md' | 'txt' | 'json'

export interface NotePatch {
  text?: string
  owner?: string
  due_text?: string
  /** YYYY-MM-DD; null clears it. */
  due_date?: string | null
  status?: ActionStatus
}

// ------------------------------------------------------------ action items (M14)

export type ActionStatusFilter = ActionStatus | 'all'
export type DueGroup = 'overdue' | 'this_week' | 'later' | 'no_date'

export interface ActionItemQuery {
  status?: ActionStatusFilter
  owner?: string
  no_owner?: boolean
  meeting_type?: MeetingType
  date_from?: string
  date_to?: string
  due?: DueGroup
  q?: string
  limit?: number
  offset?: number
}

export interface ActionItemMeeting {
  id: string
  title: string
  meeting_type: MeetingType
  status: MeetingStatus
  date: string
}

export interface ActionItemRepeat {
  note_id: number
  status: ActionStatus
  meeting: ActionItemMeeting
}

export interface ActionItem {
  id: number
  text: string
  status: ActionStatus
  owner: string | null
  due_text: string | null
  due_date: string | null
  due_group: DueGroup
  origin: 'ai' | 'user'
  locked: boolean
  evidence: number[]
  meeting: ActionItemMeeting
  /** The same task word for word in older meetings, newest first. */
  repeats: ActionItemRepeat[]
}

export interface ActionItemPage {
  items: ActionItem[]
  total: number
  counts: Record<DueGroup, number>
  limit: number
  offset: number
}

export interface ParticipantEdit {
  id?: number
  display_name: string
  email?: string | null
  role?: string | null
}

export interface Speaker {
  source: SourceName
  speaker_label: string
  segments: number
  participant_id: number | null
}

export interface MeetingListItem {
  id: string
  title: string
  meeting_type: MeetingType
  mode: RecordingMode
  status: MeetingStatus
  created_at: string
  started_at: string | null
  ended_at: string | null
  duration_ms: number
  participants: string[]
  summary_preview: string | null
}

export interface MeetingList {
  items: MeetingListItem[]
  total: number
  limit: number
  offset: number
}

export type SortField = 'relevance' | 'created_at' | 'started_at' | 'title' | 'duration'

export interface MeetingQuery {
  q?: string
  meeting_type?: MeetingType
  status?: MeetingStatus
  date_from?: string
  date_to?: string
  topic_id?: number
  sort?: SortField
  order?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

export interface UserSettings {
  mic_device_name: string | null
  system_device_name: string | null
  system_device_hint: string
  audio_app: AudioApp | null
  echo_gate_seconds: number
  stt_provider: 'local' | 'cloud' | 'fake'
  whisper_model: 'tiny' | 'base' | 'small' | 'medium' | 'large-v3'
  /** In-person meetings: label each voice (Speaker 1, Speaker 2, …). */
  voice_separation: boolean
  /** Names and terms the speech model should know how to spell (M25). */
  terms: string[]
  llm_provider: 'anthropic' | 'ollama' | 'fake'
  incremental_model: string
  final_model: string
  // Local models through Ollama (M22): loopback only; '' = not chosen
  ollama_url: string
  ollama_incremental_model: string
  ollama_final_model: string
  notes_interval_seconds: number
  notes_min_new_words: number
  default_template_id: string
  keep_raw_audio: boolean
  audio_retention_days: number | null
  meeting_retention_days: number | null
  end_detection: boolean
  end_silence_minutes: 5 | 10 | 15 | 30
  end_countdown_minutes: 1 | 2 | 5
  find_topics: boolean
  calendar_enabled: boolean
  calendar_ids: string[]
  start_reminders: boolean
  reminder_lead_minutes: 0 | 1 | 2 | 5
  // Connections (M21): MCP apps may read finished meetings
  mcp_enabled: boolean
  mcp_transcripts: boolean
  theme: ThemePreference
}

export interface SettingsView {
  values: UserSettings
  /** Set by the environment; read-only in the app. */
  locked: (keyof UserSettings)[]
}

export interface CredentialStatus {
  provider: string
  configured: boolean
  source: 'keychain' | 'environment' | 'none'
}

export interface RetentionStatus {
  last_run_at: string | null
  audio_files_deleted: number
  meetings_deleted: number
  next_run_at: string | null
}

export interface RetentionPreview {
  audio_files: number
  meetings: number
}

export interface TemplateSection {
  kind: NoteKind
  title: string
  guidance: string
}

export interface TemplateDefinition {
  summary_guidance: string
  sections: TemplateSection[]
}

export interface Template {
  id: string
  name: string
  description: string
  is_builtin: boolean
  version: number
  definition: TemplateDefinition
}

export interface TemplatePatch {
  name?: string
  description?: string
  definition?: TemplateDefinition
}

// ------------------------------------------------------------ follow-up drafts (M15)

export interface FollowupDraft {
  subject: string
  body: string
  instruction: string | null
  /** Changed by the user since it was written. */
  edited: boolean
  /** Named in the draft, but not a participant or a note's owner. */
  unknown_names: string[]
  model: string | null
  created_at: string
  updated_at: string
}

export interface FollowupState {
  meeting_id: string
  draft: FollowupDraft | null
  busy: boolean
  ready: boolean
  reason: string | null
  /** Participants' email addresses. */
  recipients: string[]
}

export interface RelatedMeeting {
  id: string
  title: string
  when: string
  /** "with Dana Reyes", "same series". */
  reasons: string[]
  /** Left out of the brief by the user. */
  excluded: boolean
}

export interface PrepActionItem {
  note_id: number
  meeting_id: string
  meeting_title: string
  text: string
  owner: string | null
  due_date: string | null
  due_text: string | null
  due_group: DueGroup
}

export interface PrepNote {
  note_id: number
  meeting_id: string
  meeting_title: string
  text: string
}

export interface PrepPoint {
  text: string
  meeting_ids: string[]
  note_ids: number[]
}

export interface PrepBrief {
  points: PrepPoint[]
  agenda: string[]
  /** Points dropped because they cited something that wasn't in the input. */
  removed: number
  related_ids: string[]
  model: string | null
  created_at: string
}

export interface PrepState {
  meeting_id: string
  related: RelatedMeeting[]
  /** Open, from the included meetings, overdue first. */
  action_items: PrepActionItem[]
  decisions: PrepNote[]
  open_questions: PrepNote[]
  brief: PrepBrief | null
  /** The related meetings changed since the brief was written. */
  stale: boolean
  busy: boolean
  ready: boolean
  reason: string | null
}

// ------------------------------------------------------------ topics (M18)

export type TopicSource = 'ai' | 'user'

export interface TopicSummary {
  id: number
  name: string
  description: string
  meetings: number
  last_date: string | null
}

export interface FailedScan {
  meeting_id: string
  meeting_title: string
  error: string | null
  scanned_at: string
}

export interface BackfillStatus {
  running: boolean
  done: number
  total: number
  failed: number
  stopped: boolean
  message: string | null
}

export interface TopicList {
  topics: TopicSummary[]
  hidden: number
  untagged: number
  failed: FailedScan[]
  backfill: BackfillStatus
}

export interface TopicNote {
  note_id: number
  kind: NoteKind
  text: string
  owner: string | null
  due_date: string | null
  due_text: string | null
  status: ActionStatus | null
  resolution: string | null
}

export interface TopicMeeting {
  id: string
  title: string
  when: string
  source: TopicSource
  decisions: TopicNote[]
  open_questions: TopicNote[]
  action_items: TopicNote[]
}

export interface TopicDetail {
  id: number
  name: string
  description: string
  meetings: TopicMeeting[]
}

export interface MeetingTopic {
  id: number
  name: string
  source: TopicSource
}

export interface MeetingTopics {
  meeting_id: string
  topics: MeetingTopic[]
  scan: { status: 'done' | 'failed'; error: string | null; scanned_at: string } | null
  busy: boolean
}

/** M21: what to paste into an MCP client; a command path, never a secret. */
export interface McpClientConfig {
  command: string
  args: string[]
  env: Record<string, string>
  claude_desktop: string
  claude_code: string
}

/** M22: a model Ollama on this Mac has pulled. */
export interface LocalModel {
  name: string
  size_bytes: number | null
  parameter_size: string | null
}

/** M22: what Ollama at the saved address has; not reaching it is an answer. */
export interface LocalModelsView {
  url: string
  reachable: boolean
  models: LocalModel[]
  error: string | null
}
