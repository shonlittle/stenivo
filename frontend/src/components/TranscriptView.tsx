import { ArrowDown } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'

import { GAP_TEXT, type Interim, formatClock } from '../lib/live'
import type { SourceName, TranscriptSegment } from '../lib/types'

const SPEAKER_STYLE: Record<string, string> = {
  Me: 'text-accent',
  Others: 'text-success',
}

interface Props {
  segments: TranscriptSegment[]
  interims: Partial<Record<SourceName, Interim>>
  emptyHint: string
  /** Segment to scroll to and highlight; a new object re-triggers the jump. */
  highlight?: { id: number } | null
}

/** Transcript with live interim lines; follows new text unless the user scrolled up. */
export function TranscriptView({ segments, interims, emptyHint, highlight = null }: Props) {
  const scroller = useRef<HTMLDivElement>(null)
  const [following, setFollowing] = useState(true)
  const interimList = Object.entries(interims).sort(([, a], [, b]) => a.start_ms - b.start_ms)

  useLayoutEffect(() => {
    const el = scroller.current
    if (el && following) el.scrollTop = el.scrollHeight
  }, [segments, interims, following])

  useEffect(() => {
    if (!highlight) return
    const line = scroller.current?.querySelector(`[data-segment-id="${highlight.id}"]`)
    // Scrolling away from the bottom also stops auto-follow (via onScroll).
    line?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  }, [highlight])

  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const onScroll = () => {
      setFollowing(el.scrollHeight - el.scrollTop - el.clientHeight < 40)
    }
    el.addEventListener('scroll', onScroll)
    return () => el.removeEventListener('scroll', onScroll)
  }, [])

  return (
    <div className="relative h-full">
      <div
        ref={scroller}
        className="h-full overflow-y-auto px-4 py-3"
        aria-live="polite"
        aria-label="Transcript"
      >
        {segments.length === 0 && interimList.length === 0 && (
          <p className="mt-8 text-center text-sm text-muted">{emptyHint}</p>
        )}
        <ol className="space-y-2.5">
          {segments.map((s) => (
            <li
              key={s.id}
              data-segment-id={s.id}
              className={`grid grid-cols-[3.5rem_1fr] gap-2 rounded text-sm leading-relaxed ${
                highlight?.id === s.id ? 'bg-accent-soft ring-1 ring-accent/40' : ''
              }`}
            >
              <time className="pt-0.5 font-mono text-xs text-muted tabular-nums">
                {formatClock(s.start_ms)}
              </time>
              {s.text === GAP_TEXT ? (
                <p className="italic text-muted">{s.text}</p>
              ) : (
                <p>
                  <span
                    className={`mr-1.5 font-medium ${SPEAKER_STYLE[s.speaker_label] ?? ''}`}
                    title={s.speaker_name ? s.speaker_label : undefined}
                  >
                    {s.speaker_name ?? s.speaker_label}
                  </span>
                  {s.text}
                </p>
              )}
            </li>
          ))}
          {interimList.map(([source, interim]) => (
            <li
              key={`interim-${source}`}
              className="grid grid-cols-[3.5rem_1fr] gap-2 text-sm leading-relaxed text-muted"
              data-testid="interim"
            >
              <time className="pt-0.5 font-mono text-xs tabular-nums">
                {formatClock(interim.start_ms)}
              </time>
              <p className="italic">
                <span className="mr-1.5 font-medium not-italic">{interim.speaker_label}</span>
                {interim.text}…
              </p>
            </li>
          ))}
        </ol>
      </div>
      {!following && (
        <button
          type="button"
          onClick={() => setFollowing(true)}
          className="absolute bottom-3 left-1/2 inline-flex -translate-x-1/2 items-center gap-1 rounded-full border border-border bg-surface px-3 py-1 text-xs shadow-sm"
        >
          <ArrowDown aria-hidden className="size-3.5" /> Jump to live
        </button>
      )}
    </div>
  )
}
