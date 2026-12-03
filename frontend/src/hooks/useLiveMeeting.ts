import { useCallback, useEffect, useReducer, useRef, useState } from 'react'

import {
  type LiveEvent,
  type LiveState,
  fromSnapshot,
  initialLive,
  mergeSegments,
  reduceLive,
} from '../lib/live'
import { getTranscriptAfter, openMeetingSocket } from '../lib/meetings'
import type { SessionSnapshot, TranscriptSegment } from '../lib/types'

type Action =
  | { kind: 'event'; event: LiveEvent }
  | { kind: 'segments'; segments: TranscriptSegment[] }
  | { kind: 'snapshot'; snapshot: SessionSnapshot }

function reducer(state: LiveState, action: Action): LiveState {
  const now = performance.now()
  switch (action.kind) {
    case 'event':
      return reduceLive(state, action.event, now)
    case 'segments':
      return { ...state, segments: mergeSegments(state.segments, action.segments) }
    case 'snapshot':
      return fromSnapshot(state, action.snapshot, now)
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
        const page = await getTranscriptAfter(meetingId, lastSegmentId.current)
        if (!disposed) dispatch({ kind: 'segments', segments: page.items })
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

  return { state, connection, applySnapshot }
}
