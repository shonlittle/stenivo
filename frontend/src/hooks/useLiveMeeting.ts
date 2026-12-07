import { useCallback, useEffect, useReducer, useRef, useState } from 'react'

import {
  type LiveEvent,
  type LiveState,
  fromSnapshot,
  initialLive,
  mergeSegments,
  reduceLive,
  withNotes,
} from '../lib/live'
import { getNotes, getTranscriptAfter, openMeetingSocket } from '../lib/meetings'
import type { NotesView, SessionSnapshot, TranscriptSegment } from '../lib/types'

type Action =
  | { kind: 'event'; event: LiveEvent }
  | { kind: 'segments'; segments: TranscriptSegment[] }
  | { kind: 'snapshot'; snapshot: SessionSnapshot }
  | { kind: 'notes'; notes: NotesView }

function reducer(state: LiveState, action: Action): LiveState {
  const now = performance.now()
  switch (action.kind) {
    case 'event':
      return reduceLive(state, action.event, now)
    case 'segments':
      return { ...state, segments: mergeSegments(state.segments, action.segments) }
    case 'snapshot':
      return fromSnapshot(state, action.snapshot, now)
    case 'notes':
      return withNotes(state, action.notes)
  }
}

export type Connection = 'connecting' | 'open' | 'reconnecting'

/**
 * Live state for one meeting: WebSocket events plus REST resync.
 *
 * On every (re)connect the server sends `hello`; we then fetch transcript
 * lines newer than the last one we have, so nothing said while disconnected
 * is lost. Reconnects back off from 0.5 s to 5 s.
 */
export function useLiveMeeting(meetingId: string) {
  const [state, dispatch] = useReducer(reducer, undefined, initialLive)
  const [connection, setConnection] = useState<Connection>('connecting')
  const lastSegmentId = useRef(0)

  useEffect(() => {
    lastSegmentId.current = state.segments.reduce((max, s) => Math.max(max, s.id), 0)
  }, [state.segments])

  useEffect(() => {
    let socket: WebSocket | null = null
    let timer: ReturnType<typeof setTimeout> | undefined
    let delay = 500
    let disposed = false

    const resync = async () => {
      try {
        const [page, notes] = await Promise.all([
          getTranscriptAfter(meetingId, lastSegmentId.current),
          getNotes(meetingId),
        ])
        if (disposed) return
        dispatch({ kind: 'segments', segments: page.items })
        dispatch({ kind: 'notes', notes })
      } catch {
        // The socket will retry; the transcript catches up on the next hello.
      }
    }

    const connect = () => {
      socket = openMeetingSocket(meetingId)
      socket.onmessage = (message: MessageEvent<string>) => {
        const event = JSON.parse(message.data) as LiveEvent
        if (event.type === 'hello') {
          delay = 500
          setConnection('open')
          void resync()
        }
        if (event.type === 'resync') {
          socket?.close()
          return
        }
        if (event.type === 'transcript.relabelled') {
          getTranscriptAfter(meetingId, 0)
            .then((page) => {
              if (!disposed) dispatch({ kind: 'segments', segments: page.items })
            })
            .catch(() => undefined) // the next hello resyncs anyway
        }
        dispatch({ kind: 'event', event })
      }
      socket.onclose = () => {
        if (disposed) return
        setConnection('reconnecting')
        timer = setTimeout(connect, delay)
        delay = Math.min(delay * 2, 5000)
      }
    }

    connect()
    return () => {
      disposed = true
      clearTimeout(timer)
      socket?.close()
    }
  }, [meetingId])

  const applySnapshot = useCallback(
    (snapshot: SessionSnapshot) => dispatch({ kind: 'snapshot', snapshot }),
    [],
  )

  const reloadNotes = useCallback(async () => {
    dispatch({ kind: 'notes', notes: await getNotes(meetingId) })
  }, [meetingId])

  /** Re-read the whole transcript, e.g. after speakers were matched to names. */
  const reloadTranscript = useCallback(async () => {
    dispatch({ kind: 'segments', segments: (await getTranscriptAfter(meetingId, 0)).items })
  }, [meetingId])

  return { state, connection, applySnapshot, reloadNotes, reloadTranscript }
}
