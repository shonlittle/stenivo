import { describe, expect, it } from 'vitest'

import {
  GAP_TEXT,
  type LiveEvent,
  type LiveState,
  elapsedMs,
  endCountdown,
  formatClock,
  fromSnapshot,
  initialLive,
  mergeSegments,
  reduceLive,
  withNotes,
} from './live'
import type { NotesView, SessionSnapshot, TranscriptSegment } from './types'

function snapshot(overrides: Partial<SessionSnapshot> = {}): SessionSnapshot {
  return {
    meeting_id: 'm',
    status: 'recording',
    mode: 'virtual',
    live: true,
    elapsed_ms: 1000,
    allowed_actions: ['pause', 'stop'],
    sources: [{ source: 'mic', state: 'active', device_name: 'Mic', warnings: [] }],
    transcription: { provider: 'fake', is_local: true, state: 'ok', message: null },
    seq: 1,
    ...overrides,
  }
}

function apply(events: LiveEvent[], state: LiveState = initialLive()): LiveState {
  return events.reduce((s, e) => reduceLive(s, e, 0), state)
}

const final = (seq: number, id: number, start: number, text = 'hello'): LiveEvent => ({
  type: 'transcript.final',
  seq,
  segment_id: id,
  source: 'mic',
  speaker_label: 'Me',
  start_ms: start,
  end_ms: start + 500,
  text,
})

describe('reduceLive', () => {
  it('ignores events it has already applied', () => {
    const state = apply([
      { type: 'hello', seq: 0, snapshot: snapshot() },
      final(1, 1, 0),
      final(1, 2, 100, 'duplicate seq'),
    ])
    expect(state.segments.map((s) => s.id)).toEqual([1])
  })

  it('starts a new baseline on every hello (backend restarted)', () => {
    let state = apply([{ type: 'hello', seq: 0, snapshot: snapshot() }, final(50, 1, 0)])
    expect(state.seq).toBe(50)
    // New process: numbering starts again from 1.
    state = apply([{ type: 'hello', seq: 0, snapshot: snapshot() }, final(1, 2, 1000)], state)
    expect(state.segments.map((s) => s.id)).toEqual([1, 2])
  })

  it('replaces the interim line when the final arrives', () => {
    const state = apply([
      {
        type: 'transcript.interim',
        seq: 1,
        source: 'mic',
        speaker_label: 'Me',
        start_ms: 0,
        text: 'hel',
      },
      final(2, 7, 0, 'hello there'),
    ])
    expect(state.interims).toEqual({})
    expect(state.segments[0]?.text).toBe('hello there')
  })

  it('clears an interim with empty text', () => {
    const state = apply([
      {
        type: 'transcript.interim',
        seq: 1,
        source: 'system',
        speaker_label: 'Others',
        start_ms: 0,
        text: 'x',
      },
      {
        type: 'transcript.interim',
        seq: 2,
        source: 'system',
        speaker_label: 'Others',
        start_ms: 0,
        text: '',
      },
    ])
    expect(state.interims).toEqual({})
  })

  it('records gaps as transcript lines', () => {
    const state = apply([
      { type: 'transcript.gap', seq: 1, segment_id: 3, source: 'mic', start_ms: 0, end_ms: 900 },
    ])
    expect(state.segments[0]?.text).toBe(GAP_TEXT)
  })

  it('tracks levels, source state and warnings', () => {
    const state = apply([
      { type: 'audio.level', seq: 1, source: 'mic', level: 0.5, peak: 0.7 },
      {
        type: 'source.status',
        seq: 2,
        source: 'mic',
        state: 'lost',
        device_name: 'USB',
        message: null,
      },
      {
        type: 'audio.warning',
        seq: 3,
        source: 'mic',
        code: 'device_lost',
        message: 'gone',
        active: true,
      },
    ])
    expect(state.sources.mic).toMatchObject({ level: 0.5, state: 'lost', device: 'USB' })
    expect(state.sources.mic?.warnings).toEqual({ device_lost: 'gone' })
    const cleared = reduceLive(
      state,
      {
        type: 'audio.warning',
        seq: 4,
        source: 'mic',
        code: 'device_lost',
        message: '',
        active: false,
      },
      0,
    )
    expect(cleared.sources.mic?.warnings).toEqual({})
  })

  it('tracks transcription health', () => {
    const state = apply([
      { type: 'transcription.status', seq: 1, state: 'degraded', message: 'Retrying' },
    ])
    expect(state.transcription).toEqual({ state: 'degraded', message: 'Retrying' })
  })
})

describe('snapshots', () => {
  it('keeps newer live source state over an older REST snapshot', () => {
    const state = apply([
      { type: 'hello', seq: 0, snapshot: snapshot() },
      {
        type: 'source.status',
        seq: 5,
        source: 'mic',
        state: 'paused',
        device_name: null,
        message: null,
      },
    ])
    const after = fromSnapshot(state, snapshot({ status: 'paused', seq: 4 }), 0)
    expect(after.snapshot?.status).toBe('paused')
    expect(after.sources.mic?.state).toBe('paused')
  })

  it('clears meters and interims when the meeting is no longer live', () => {
    const state = apply([
      { type: 'hello', seq: 0, snapshot: snapshot() },
      { type: 'audio.level', seq: 1, source: 'mic', level: 0.9, peak: 0.9 },
      {
        type: 'transcript.interim',
        seq: 2,
        source: 'mic',
        speaker_label: 'Me',
        start_ms: 0,
        text: 'x',
      },
      {
        type: 'session.state',
        seq: 3,
        snapshot: snapshot({ status: 'completed', live: false, sources: [] }),
      },
    ])
    expect(state.sources).toEqual({})
    expect(state.interims).toEqual({})
  })
})

describe('timer', () => {
  it('advances only while recording live', () => {
    const recording = fromSnapshot(initialLive(), snapshot({ elapsed_ms: 5000 }), 100)
    expect(elapsedMs(recording, 1100)).toBe(6000)
    const paused = fromSnapshot(
      initialLive(),
      snapshot({ status: 'paused', elapsed_ms: 5000 }),
      100,
    )
    expect(elapsedMs(paused, 9999)).toBe(5000)
    expect(elapsedMs(initialLive(), 1000)).toBe(0)
  })

  it('formats clock time', () => {
    expect(formatClock(0)).toBe('00:00')
    expect(formatClock(65_400)).toBe('01:05')
    expect(formatClock(3_726_000)).toBe('1:02:06')
  })
})

describe('mergeSegments', () => {
  const seg = (id: number, start: number, text = 't'): TranscriptSegment => ({
    id,
    source: 'mic',
    speaker_label: 'Me',
    start_ms: start,
    end_ms: start + 1,
    text,
    edited: false,
  })

  it('dedupes by id and sorts by time', () => {
    const merged = mergeSegments([seg(2, 200), seg(1, 100)], [seg(3, 150), seg(2, 200, 'new')])
    expect(merged.map((s) => s.id)).toEqual([1, 3, 2])
    expect(merged[2]?.text).toBe('new')
  })
})

describe('notes', () => {
  const notes = (revision: number, text = 'n'): NotesView => ({
    meeting_id: 'm',
    items: [
      {
        id: 1,
        kind: 'decision',
        text,
        origin: 'ai',
        status: null,
        owner: null,
        due_text: null,
        due_date: null,
        resolution: null,
        locked: false,
        deleted: false,
        evidence: [1],
        revision: 1,
      },
    ],
    final_summary: null,
    rolling_summary: '',
    revision,
    status: { state: 'idle', message: null, last_run_at: null },
    usage: {
      calls: 0,
      failed_calls: 0,
      input_tokens: 0,
      output_tokens: 0,
      cache_read_tokens: 0,
      last_call_input_tokens: 0,
      last_call_output_tokens: 0,
    },
  })

  it('applies live notes events and status', () => {
    const state = apply([
      {
        type: 'notes.status',
        seq: 1,
        status: { state: 'running', message: null, last_run_at: null },
      },
      { type: 'notes.updated', seq: 2, notes: notes(3, 'live') },
    ])
    expect(state.notes?.items[0]?.text).toBe('live')
    expect(state.notesStatus?.state).toBe('idle')
  })

  it('ignores an older REST view but accepts edits at the same revision', () => {
    const state = apply([{ type: 'notes.updated', seq: 1, notes: notes(3, 'live') }])
    expect(withNotes(state, notes(2, 'old')).notes?.items[0]?.text).toBe('live')
    expect(withNotes(state, notes(3, 'edited')).notes?.items[0]?.text).toBe('edited')
  })
})

describe('has the meeting ended?', () => {
  const check = { reason: 'farewell' as const, seconds_left: 120, silent_seconds: 60 }

  it('opens, counts down and closes from events', () => {
    let state = apply([{ type: 'hello', seq: 0, snapshot: snapshot() }])
    state = reduceLive(state, { type: 'session.end_check', seq: 2, active: true, check }, 1000)
    expect(state.endCheck).toEqual(check)
    expect(endCountdown(state, 31_000)).toBe(90)
    expect(endCountdown(state, 500_000)).toBe(0)
    state = reduceLive(state, { type: 'session.end_check', seq: 3, active: false, check: null }, 0)
    expect(state.endCheck).toBeNull()
    expect(endCountdown(state, 0)).toBe(0)
  })

  it('comes back with the snapshot after a reload', () => {
    const state = fromSnapshot(initialLive(), snapshot({ end_check: check }), 5)
    expect(state.endCheck).toEqual(check)
    expect(state.endCheckAt).toBe(5)
  })

  it('closes when the recording is no longer live', () => {
    let state = fromSnapshot(initialLive(), snapshot({ end_check: check }), 0)
    state = fromSnapshot(state, snapshot({ status: 'finalizing', live: false, seq: 4 }), 0)
    expect(state.endCheck).toBeNull()
  })
})
