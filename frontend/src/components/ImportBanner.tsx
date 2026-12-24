import { AlertTriangle, FileAudio } from 'lucide-react'

import { importPercent, timeLeft } from '../lib/imports'
import type { ImportView } from '../lib/types'

interface Props {
  progress: ImportView | null
  busy: boolean
  onCancel: () => void
  onRetry: () => void
}

/** How far an import is, with a way out (M24). */
export function ImportBanner({ progress, busy, onCancel, onRetry }: Props) {
  const failed = progress?.state === 'failed'
  const percent = progress ? importPercent(progress.position_ms, progress.duration_ms) : 0
  const text = !progress
    ? 'Preparing the import…'
    : failed
      ? 'The import stopped.'
      : progress.state === 'waiting'
        ? `Waiting at ${percent}% while a meeting is being recorded. It continues by itself.`
        : ['Transcribing the recording', `${percent}%`, timeLeft(progress.seconds_left)]
            .filter(Boolean)
            .join(' · ')
  const Icon = failed ? AlertTriangle : FileAudio
  return (
    <div
      role={failed ? 'alert' : 'group'}
      aria-label="Import"
      className={`space-y-2 rounded-md border px-3 py-2 text-sm ${
        failed ? 'border-warning/40 bg-warning/10' : 'border-border bg-surface'
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Icon aria-hidden className="size-4 shrink-0" />
        <span className="min-w-0 flex-1">{text}</span>
        {failed && (
          <button
            type="button"
            disabled={busy}
            onClick={onRetry}
            className="rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-on-accent disabled:opacity-50"
          >
            Try again
          </button>
        )}
        <button
          type="button"
          disabled={busy}
          onClick={onCancel}
          className="rounded-md border border-border px-2.5 py-1 text-xs font-medium disabled:opacity-50"
        >
          Cancel import
        </button>
      </div>
      <div
        role="progressbar"
        aria-label="Import progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-1.5 overflow-hidden rounded-full bg-border"
      >
        <div className="h-full bg-accent" style={{ width: `${percent}%` }} />
      </div>
      {progress?.message && <p className="text-xs text-muted">{progress.message}</p>}
      {!failed && (
        <p className="text-xs text-muted">
          You can leave this page. The notes and summary are written once at the end.
        </p>
      )}
    </div>
  )
}
