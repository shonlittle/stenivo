import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { Link } from 'react-router'

import { getActiveSession } from '../lib/meetings'

const BASE_TITLE = 'Stenivo'

/** App-wide, always-visible recording indicator (and window title). */
export function RecordingIndicator() {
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
      className="mx-2 mb-2 flex items-center gap-2 rounded-md bg-recording px-3 py-2 text-sm font-medium text-white"
    >
      <span aria-hidden className="size-2 animate-pulse rounded-full bg-white" />
      Recording — open meeting
    </Link>
  )
}
