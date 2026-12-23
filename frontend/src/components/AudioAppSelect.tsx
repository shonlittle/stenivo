import { useQuery } from '@tanstack/react-query'

import { getAudioApps } from '../lib/meetings'
import type { AudioApp } from '../lib/types'

const REFRESH_MS = 5000

/**
 * Which sound "This Mac" records: everything, or only the call app (M23).
 *
 * `choice` is what the user picked here (null = nothing yet, '' = everything).
 * Until then the app from last time is shown, if it is using audio; the server
 * applies the same rule when no choice is sent.
 */
export function AudioAppSelect({
  choice,
  remembered,
  onChange,
  className,
}: {
  choice: string | null
  remembered: AudioApp | null
  onChange: (bundleId: string) => void
  className: string
}) {
  const query = useQuery({
    queryKey: ['audio-apps'],
    queryFn: getAudioApps,
    refetchInterval: REFRESH_MS, // the call app is often opened after this page
  })
  const apps = query.data?.apps ?? []
  const running = (id: string) => apps.some((a) => a.bundle_id === id)
  const fallback = remembered && running(remembered.bundle_id) ? remembered.bundle_id : ''
  const value = choice ?? fallback
  const gone = value !== '' && !running(value)
  const missing = choice === null && query.data && remembered && !running(remembered.bundle_id)
  const error = query.error?.message ?? query.data?.error

  const hint = error
    ? error
    : missing
      ? `${remembered.name} isn't using audio right now, so everything is recorded.`
      : gone
        ? "That app isn't using audio any more. Open it again or choose another."
        : value
          ? 'Other apps are left out. In a browser, every tab is recorded.'
          : 'For Safari and FaceTime calls, keep Everything on this Mac.'

  return (
    <div className="space-y-1.5">
      <label className="block space-y-1.5">
        <span className="text-sm font-medium">Record sound from</span>
        <select
          className={className}
          value={value}
          aria-describedby="audio-app-hint"
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">Everything on this Mac</option>
          {apps.map((a) => (
            <option key={a.bundle_id} value={a.bundle_id}>
              {a.name}
              {a.uses_microphone ? ' (using the microphone)' : ''}
            </option>
          ))}
          {gone && <option value={value}>Not available</option>}
        </select>
      </label>
      <p id="audio-app-hint" className="text-xs text-muted">
        {hint}
      </p>
    </div>
  )
}
