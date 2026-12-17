import { DoorOpen } from 'lucide-react'
import { useEffect, useRef } from 'react'

import { formatClock } from '../lib/live'
import type { EndCheck } from '../lib/types'

interface Props {
  check: EndCheck
  /** Seconds until the recording stops by itself. */
  secondsLeft: number
  busy: boolean
  onStop: () => void
  onKeep: (stopAsking: boolean) => void
}

function why(check: EndCheck): string {
  if (check.reason === 'farewell') return 'It sounds like everyone said goodbye.'
  const minutes = Math.max(1, Math.round(check.silent_seconds / 60))
  return `Nobody has spoken for ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}.`
}

/**
 * "Has the meeting ended?" (M17, D47). The backend runs the countdown and stops the
 * recording itself, so this only shows the question and answers it.
 */
export function EndCheckBanner({ check, secondsLeft, busy, onStop, onKeep }: Props) {
  const region = useRef<HTMLDivElement>(null)
  // Focus (not a live region): the countdown changes every second and would be re-read.
  useEffect(() => {
    region.current?.focus()
  }, [])
  const button =
    'rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50 focus-visible:outline-2'
  return (
    <div
      ref={region}
      tabIndex={-1}
      role="region"
      aria-label="Has the meeting ended?"
      className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-sm outline-none"
    >
      <DoorOpen aria-hidden className="size-5 shrink-0" />
      <div className="min-w-0 flex-1">
        <p className="font-medium">Has the meeting ended?</p>
        <p className="text-muted">
          {why(check)} Recording stops in{' '}
          <time className="font-mono tabular-nums">{formatClock(secondsLeft * 1000)}</time> unless
          you keep it going.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className={`${button} bg-text text-bg`}
          disabled={busy}
          onClick={onStop}
        >
          Stop now
        </button>
        <button
          type="button"
          className={`${button} border border-border bg-surface`}
          disabled={busy}
          onClick={() => onKeep(false)}
        >
          Keep recording
        </button>
        <button
          type="button"
          className={`${button} text-muted underline-offset-2 hover:underline`}
          disabled={busy}
          onClick={() => onKeep(true)}
        >
          Don’t ask in this meeting
        </button>
      </div>
    </div>
  )
}
