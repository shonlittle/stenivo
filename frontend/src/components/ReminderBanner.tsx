import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'

import { getAppInfo } from '../lib/api'
import { timeRange } from '../lib/calendar'
import { dismissReminder, getReminders, recordReminder } from '../lib/reminders'
import type { Reminder } from '../lib/types'
import { ConsentDialog } from './ConsentDialog'

const POLL_MS = 15_000

/**
 * App-wide "Record this meeting?" banner (M20, D55): a calendar meeting is
 * starting. Nothing records without a click, and the usual consent reminder
 * comes first. The backend also posts a notification without content and
 * brings the window forward, so a hidden window still gets the question.
 */
export function ReminderBanner() {
  const client = useQueryClient()
  const navigate = useNavigate()
  const { data } = useQuery({
    queryKey: ['reminders'],
    queryFn: getReminders,
    refetchInterval: POLL_MS,
    refetchOnWindowFocus: true,
  })
  const info = useQuery({ queryKey: ['app-info'], queryFn: getAppInfo })
  const [pending, setPending] = useState<{ reminder: Reminder; join: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const reminders = data?.reminders ?? []
  if (reminders.length === 0 && !pending && !error) return null

  const refresh = async () => {
    await client.invalidateQueries({ queryKey: ['reminders'] })
    await client.invalidateQueries({ queryKey: ['active-session'] })
  }

  const record = async () => {
    if (!pending) return
    const { reminder, join } = pending
    setPending(null)
    // Opened in the click itself, so the browser doesn't block it as a pop-up.
    if (join && reminder.join_url) window.open(reminder.join_url, '_blank', 'noopener,noreferrer')
    setBusy(true)
    setError(null)
    try {
      const result = await recordReminder(reminder.id, join)
      await refresh()
      void navigate(
        `/meetings/${result.meeting_id}/live`,
        result.error ? { state: { error: result.error } } : undefined,
      )
    } catch (e) {
      setError((e as Error).message)
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  const dismiss = async (id: string) => {
    setError(null)
    try {
      await dismissReminder(id)
    } catch (e) {
      setError((e as Error).message)
    }
    await refresh()
  }

  const button = 'rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50'
  return (
    <>
      {reminders.length > 0 && (
        <section
          aria-label="Meeting starting"
          aria-live="polite"
          className="border-b border-border bg-accent-soft px-5 py-2.5"
        >
          {reminders.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <CalendarClock aria-hidden className="size-4 shrink-0 text-accent" />
              <p className="min-w-0 flex-1 text-sm">
                <span className="font-medium">Record this meeting?</span> <span>{r.title}</span>
                <span className="whitespace-nowrap text-muted">
                  {' · '}
                  {timeRange(r.start, r.end)}
                  {r.attendees.length > 0 &&
                    ` · ${r.attendees.length} ${r.attendees.length === 1 ? 'person' : 'people'}`}
                </span>
              </p>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setPending({ reminder: r, join: false })}
                  className={`${button} bg-recording text-on-recording`}
                >
                  Record
                </button>
                {r.join_url && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setPending({ reminder: r, join: true })}
                    className={`${button} border border-border bg-surface`}
                  >
                    Join and record
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void dismiss(r.id)}
                  className={`${button} text-muted hover:text-text`}
                >
                  Not this one
                </button>
              </div>
            </div>
          ))}
        </section>
      )}
      {error && (
        <p role="alert" className="border-b border-border px-5 py-1.5 text-xs text-recording">
          {error}
        </p>
      )}
      <ConsentDialog
        open={pending !== null}
        localTranscription={info.data?.processing.transcription_is_local ?? true}
        onConfirm={() => void record()}
        onCancel={() => setPending(null)}
      />
    </>
  )
}
