import { CircleDot, Pause, Play, Square } from 'lucide-react'

import type { MeetingStatus, SessionAction } from '../lib/types'

interface Props {
  status: MeetingStatus
  allowed: SessionAction[]
  busy: boolean
  onAction: (action: SessionAction) => void
}

const base =
  'inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50'

export function SessionControls({ status, allowed, busy, onAction }: Props) {
  const can = (action: SessionAction) => allowed.includes(action) && !busy
  return (
    <div className="flex items-center gap-2">
      {allowed.includes('start') && (
        <button
          type="button"
          className={`${base} bg-recording text-on-recording`}
          disabled={!can('start')}
          onClick={() => onAction('start')}
        >
          <CircleDot aria-hidden className="size-4" />
          {status === 'interrupted' ? 'Resume recording' : 'Start recording'}
        </button>
      )}
      {allowed.includes('pause') && (
        <button
          type="button"
          className={`${base} border border-border bg-surface`}
          disabled={!can('pause')}
          onClick={() => onAction('pause')}
        >
          <Pause aria-hidden className="size-4" /> Pause
        </button>
      )}
      {allowed.includes('resume') && (
        <button
          type="button"
          className={`${base} border border-border bg-surface`}
          disabled={!can('resume')}
          onClick={() => onAction('resume')}
        >
          <Play aria-hidden className="size-4" /> Resume
        </button>
      )}
      {allowed.includes('stop') && (
        <button
          type="button"
          className={`${base} bg-text text-bg`}
          disabled={!can('stop')}
          onClick={() => onAction('stop')}
        >
          <Square aria-hidden className="size-4" /> Stop
        </button>
      )}
      {allowed.includes('finish') && (
        <button
          type="button"
          className={`${base} border border-border bg-surface`}
          disabled={!can('finish')}
          onClick={() => onAction('finish')}
        >
          {status === 'needs_attention' ? 'Retry summary' : 'Finish meeting'}
        </button>
      )}
    </div>
  )
}

export function RecordingBadge({ status }: { status: MeetingStatus }) {
  if (status === 'recording') {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-recording px-2 py-0.5 text-xs font-semibold tracking-wide text-on-recording">
        <span
          aria-hidden
          className="size-1.5 animate-pulse rounded-full bg-on-recording motion-reduce:animate-none"
        />
        REC
      </span>
    )
  }
  const labels: Partial<Record<MeetingStatus, string>> = {
    paused: 'Paused',
    finalizing: 'Writing summary…',
    completed: 'Saved',
    interrupted: 'Interrupted',
    needs_attention: 'Needs attention',
    draft: 'Not started',
    importing: 'Importing',
  }
  return (
    <span className="rounded-full border border-border px-2 py-0.5 text-xs text-muted">
      {labels[status] ?? status}
    </span>
  )
}
