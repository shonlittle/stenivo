/**
 * Live meeting state: a pure reducer over WebSocket events plus REST data.
 *
 * Events carry a monotonic `seq`; anything at or below the last applied seq is
 * ignored, so replays after a reconnect are harmless. Final transcript lines
 * are keyed by segment id, so REST resync and live events merge cleanly.
 */

import type {
  EndCheck,
  ImportView,
  NotesStatus,
  NotesView,
  SessionSnapshot,
  SourceName,
  TranscriptSegment,
} from './types'

export interface Interim {
  speaker_label: string
  start_ms: number
  text: string
}

export interface SourceLive {
  level: number
  peak: number
  state: string | null
  device: string | null
  warnings: Record<string, string>
}

export interface LiveState {
  seq: number
  snapshot: SessionSnapshot | null
  snapshotAt: number // performance.now() when the snapshot arrived (drives the timer)
  sources: Partial<Record<SourceName, SourceLive>>
  segments: TranscriptSegment[]
  interims: Partial<Record<SourceName, Interim>>
  transcription: { state: 'ok' | 'degraded'; message: string | null }
  notes: NotesView | null
  notesStatus: NotesStatus | null
  /** "Has the meeting ended?" and when it arrived (performance.now(), for the countdown). */
  endCheck: EndCheck | null
  endCheckAt: number
}

export type LiveEvent =
  | { type: 'hello'; seq: number; snapshot: SessionSnapshot }
  | { type: 'session.state'; seq: number; snapshot: SessionSnapshot }
  | { type: 'audio.level'; seq: number; source: SourceName; level: number; peak: number }
  | {
      type: 'source.status'
      seq: number
      source: SourceName
      state: string
      device_name: string | null
      message: string | null
    }
  | {
      type: 'audio.warning'
      seq: number
      source: SourceName
      code: string
      message: string
      active: boolean
    }
  | {
      type: 'transcript.interim'
      seq: number
      source: SourceName
      speaker_label: string
      start_ms: number
      text: string
    }
  | {
      type: 'transcript.final'
      seq: number
      segment_id: number
      source: SourceName
      speaker_label: string
      start_ms: number
      end_ms: number
      text: string
    }
  | {
      type: 'transcript.gap'
      seq: number
      segment_id: number
      source: SourceName
      start_ms: number
      end_ms: number
    }
  | { type: 'transcription.status'; seq: number; state: 'ok' | 'degraded'; message: string | null }
  | { type: 'notes.updated'; seq: number; notes: NotesView }
  | { type: 'notes.status'; seq: number; status: NotesStatus }
  | { type: 'ping'; seq: number }
  | { type: 'session.end_check'; seq: number; active: boolean; check: EndCheck | null }
  /** Speaker labels settled at the end of an in-person meeting: re-read the transcript. */
  | { type: 'transcript.relabelled'; seq: number }
  | { type: 'import.progress'; seq: number; progress: ImportView }
  | { type: 'resync' }

export const GAP_TEXT = '[Transcription unavailable for this part]'

export function initialLive(): LiveState {
  return {
    seq: 0,
    snapshot: null,
    snapshotAt: 0,
    sources: {},
    segments: [],
    interims: {},
    transcription: { state: 'ok', message: null },
    notes: null,
    notesStatus: null,
    endCheck: null,
    endCheckAt: 0,
  }
}

/** Apply notes fetched over REST unless live events already brought newer ones. */
export function withNotes(state: LiveState, view: NotesView): LiveState {
  if (state.notes && view.revision < state.notes.revision) return state
  return { ...state, notes: view, notesStatus: state.notesStatus ?? view.status }
}

function source(state: LiveState, name: SourceName): SourceLive {
  return state.sources[name] ?? { level: 0, peak: 0, state: null, device: null, warnings: {} }
}

/** Insert or replace segments by id, keeping time order. */
export function mergeSegments(
  current: TranscriptSegment[],
  incoming: TranscriptSegment[],
): TranscriptSegment[] {
  if (incoming.length === 0) return current
  const byId = new Map(current.map((s) => [s.id, s]))
  for (const segment of incoming) byId.set(segment.id, segment)
  return [...byId.values()].sort((a, b) => a.start_ms - b.start_ms || a.id - b.id)
}

export function fromSnapshot(state: LiveState, snapshot: SessionSnapshot, now: number): LiveState {
  const sources = { ...state.sources }
  // A snapshot from a REST response can be older than live events already
  // applied; per-source state from the stream wins then.
  const stale = snapshot.seq < state.seq
  for (const view of stale ? [] : snapshot.sources) {
    const prev = source(state, view.source)
    sources[view.source] = {
      ...prev,
      state: view.state,
      device: view.device_name,
      warnings: Object.fromEntries(view.warnings.map((w) => [w.code, w.message])),
    }
  }
  return {
    ...state,
    snapshot,
    snapshotAt: now,
    sources: snapshot.live ? sources : {},
    transcription: snapshot.transcription
      ? {
          state: snapshot.transcription.state === 'degraded' ? 'degraded' : 'ok',
          message: snapshot.transcription.message,
        }
      : state.transcription,
    interims: snapshot.live ? state.interims : {},
    ...(stale
      ? {}
      : { endCheck: snapshot.live ? (snapshot.end_check ?? null) : null, endCheckAt: now }),
  }
}

export function reduceLive(state: LiveState, event: LiveEvent, now: number): LiveState {
  if (event.type === 'resync') return state
  if (event.type === 'hello') {
    // Each connection starts a new baseline: after a backend restart its event
    // numbering starts over, and anything missed comes back via REST resync.
    return fromSnapshot({ ...state, seq: event.seq }, event.snapshot, now)
  }
  if (event.seq <= state.seq) return state
  const next = { ...state, seq: event.seq }

  switch (event.type) {
    case 'ping':
    case 'transcript.relabelled':
      return next
    case 'session.state':
      return fromSnapshot(next, event.snapshot, now)
    case 'audio.level': {
      const prev = source(next, event.source)
      return {
        ...next,
        sources: {
          ...next.sources,
          [event.source]: { ...prev, level: event.level, peak: event.peak },
        },
      }
    }
    case 'source.status': {
      const prev = source(next, event.source)
      return {
        ...next,
        sources: {
          ...next.sources,
          [event.source]: { ...prev, state: event.state, device: event.device_name ?? prev.device },
        },
      }
    }
    case 'audio.warning': {
      const prev = source(next, event.source)
      const warnings = { ...prev.warnings }
      if (event.active) warnings[event.code] = event.message
      else delete warnings[event.code]
      return { ...next, sources: { ...next.sources, [event.source]: { ...prev, warnings } } }
    }
    case 'transcript.interim': {
      const interims = { ...next.interims }
      if (event.text) {
        interims[event.source] = {
          speaker_label: event.speaker_label,
          start_ms: event.start_ms,
          text: event.text,
        }
      } else {
        delete interims[event.source]
      }
      return { ...next, interims }
    }
    case 'transcript.final': {
      const interims = { ...next.interims }
      delete interims[event.source]
      return {
        ...next,
        interims,
        segments: mergeSegments(next.segments, [
          {
            id: event.segment_id,
            source: event.source,
            speaker_label: event.speaker_label,
            start_ms: event.start_ms,
            end_ms: event.end_ms,
            text: event.text,
            edited: false,
          },
        ]),
      }
    }
    case 'transcript.gap':
      return {
        ...next,
        segments: mergeSegments(next.segments, [
          {
            id: event.segment_id,
            source: event.source,
            speaker_label: '—',
            start_ms: event.start_ms,
            end_ms: event.end_ms,
            text: GAP_TEXT,
            edited: false,
          },
        ]),
      }
    case 'transcription.status':
      return { ...next, transcription: { state: event.state, message: event.message } }
    case 'notes.updated':
      return { ...next, notes: event.notes, notesStatus: event.notes.status }
    case 'notes.status':
      return { ...next, notesStatus: event.status }
    case 'import.progress':
      return next.snapshot
        ? { ...next, snapshot: { ...next.snapshot, importing: event.progress } }
        : next
    case 'session.end_check':
      return { ...next, endCheck: event.active ? event.check : null, endCheckAt: now }
  }
}

/** Elapsed time shown by the timer: snapshot value, advanced only while recording. */
export function elapsedMs(state: LiveState, now: number): number {
  const snap = state.snapshot
  if (!snap) return 0
  if (snap.status !== 'recording' || !snap.live) return snap.elapsed_ms
  return snap.elapsed_ms + Math.max(0, now - state.snapshotAt)
}

/** Seconds until an open "has the meeting ended?" stops the recording. */
export function endCountdown(state: LiveState, now: number): number {
  if (!state.endCheck) return 0
  return Math.max(0, state.endCheck.seconds_left - (now - state.endCheckAt) / 1000)
}

export function formatClock(ms: number): string {
  const total = Math.floor(ms / 1000)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const pad = (n: number) => String(n).padStart(2, '0')
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
}
