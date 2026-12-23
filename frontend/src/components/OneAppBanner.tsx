import { Volume2 } from 'lucide-react'

/** Says that only one app's sound is recorded, with the way out (M23). */
export function OneAppBanner({
  app,
  busy,
  onWiden,
}: {
  app: string
  busy: boolean
  onWiden: () => void
}) {
  return (
    <div
      role="status"
      className="flex items-center gap-2 rounded-md border border-border bg-surface px-3 py-1.5 text-sm text-muted"
    >
      <Volume2 aria-hidden className="size-4 shrink-0" />
      <span>Recording only the sound from {app}.</span>
      <button
        type="button"
        disabled={busy}
        onClick={onWiden}
        className="ml-auto shrink-0 rounded-md border border-border px-2 py-0.5 font-medium text-text hover:bg-accent-soft disabled:opacity-50"
      >
        Record everything
      </button>
    </div>
  )
}
