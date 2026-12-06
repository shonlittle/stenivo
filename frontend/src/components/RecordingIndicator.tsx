import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Link } from 'react-router'

import { getActiveSession } from '../lib/meetings'

const BASE_TITLE = 'Stenivo'

/** App-wide, always-visible recording indicator (and window title). */
export function RecordingIndicator({ compact = false }: { compact?: boolean }) {
  const { data } = useQuery({
    queryKey: ['active-session'],
    queryFn: getActiveSession,
    refetchInterval: 3000,
  })
  const meetingId = data?.meeting_id ?? null

  useEffect(() => {
    document.title = meetingId ? `● REC — ${BASE_TITLE}` : BASE_TITLE
  }, [meetingId])

  if (!meetingId) return null
  return (
    <Link
      to={`/meetings/${meetingId}/live`}
      title={compact ? 'Recording — open meeting' : undefined}
      className={`mx-2 mb-2 flex items-center gap-2 rounded-md bg-recording py-2 text-sm font-medium text-on-recording ${
        compact ? 'justify-center px-0' : 'px-3'
      }`}
    >
      <span
        aria-hidden
        className="size-2 animate-pulse rounded-full bg-on-recording motion-reduce:animate-none"
      />
      <span className={compact ? 'sr-only' : undefined}>Recording — open meeting</span>
    </Link>
  )
}
