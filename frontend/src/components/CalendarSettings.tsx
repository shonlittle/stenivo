import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Lock } from 'lucide-react'
import { useEffect, useState } from 'react'

import { getCalendar, requestCalendarAccess } from '../lib/calendar'
import type { CalendarState, UserSettings } from '../lib/types'

/**
 * Settings › Calendar (M19, D50): off until turned on; turning it on asks
 * macOS once; the user picks which calendars count (none picked = all).
 * M20 adds the start reminder under it (D56).
 */
export function CalendarSettings({
  values,
  locked,
  save,
}: {
  values: UserSettings
  locked: Set<string>
  save: (patch: Partial<UserSettings>) => Promise<unknown>
}) {
  const client = useQueryClient()
  const calendar = useQuery({ queryKey: ['calendar'], queryFn: getCalendar })
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const state = calendar.data

  // New meeting links here as /settings#calendar.
  useEffect(() => {
    if (window.location.hash === '#calendar') {
      document.getElementById('calendar')?.scrollIntoView?.({ block: 'start' })
    }
  }, [])

  const ask = async () => {
    setAsking(true)
    setError(null)
    try {
      client.setQueryData<CalendarState>(['calendar'], await requestCalendarAccess())
      await client.invalidateQueries({ queryKey: ['calendar-upcoming'] })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setAsking(false)
    }
  }

  const toggle = async (on: boolean) => {
    await save({ calendar_enabled: on })
    await client.invalidateQueries({ queryKey: ['calendar-upcoming'] })
    if (on && state?.status === 'not_asked') await ask()
    else await calendar.refetch()
  }

  const ids = state?.calendars.map((c) => c.id) ?? []
  const chosen = new Set(values.calendar_ids.filter((id) => ids.includes(id)))
  const all = chosen.size === 0
  const choose = async (id: string, on: boolean) => {
    const next = new Set(all ? ids : chosen)
    if (on) next.add(id)
    else next.delete(id)
    // Every calendar ticked is the same as "all" (and stays all when new ones appear).
    await save({ calendar_ids: next.size === ids.length ? [] : [...next] })
    await client.invalidateQueries({ queryKey: ['calendar-upcoming'] })
  }

  return (
    <section
      id="calendar"
      aria-labelledby="calendar-heading"
      className="mt-6 rounded-lg border border-border bg-surface p-4"
    >
      <h2 id="calendar-heading" className="text-base font-semibold">
        Calendar
      </h2>
      <p className="mt-0.5 text-xs text-muted">
        New meeting can list today's and tomorrow's events from this Mac's Calendar app.
      </p>
      <div className="mt-4 space-y-3">
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={values.calendar_enabled}
            disabled={locked.has('calendar_enabled') || asking}
            onChange={(e) => void toggle(e.target.checked).catch(() => undefined)}
          />
          <span>
            <span className="font-medium">Show upcoming meetings from Calendar</span>
            {locked.has('calendar_enabled') && (
              <Lock aria-label="Set by the environment" className="ml-1 inline size-3.5" />
            )}
            <span className="block text-xs text-muted">
              Picking an event fills the title and the invited people with their emails. Uses the
              accounts already in Calendar (iCloud, Google, Exchange). Read-only: Stenivo never
              changes your calendar, sends nothing anywhere and never keeps the event notes.
            </span>
          </span>
        </label>

        {values.calendar_enabled && state && (
          <Status state={state} asking={asking} onAsk={ask} onRecheck={() => calendar.refetch()} />
        )}
        {error && (
          <p role="alert" className="text-xs text-recording">
            {error}
          </p>
        )}

        {values.calendar_enabled && state?.status === 'granted' && state.calendars.length > 0 && (
          <fieldset className="space-y-1.5">
            <legend className="text-sm font-medium">Calendars to use</legend>
            {state.calendars.map((c) => (
              <label key={c.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={all || chosen.has(c.id)}
                  // The last ticked calendar stays: none ticked would mean all.
                  disabled={!all && chosen.size === 1 && chosen.has(c.id)}
                  onChange={(e) => void choose(c.id, e.target.checked).catch(() => undefined)}
                />
                <span
                  aria-hidden
                  className="size-2.5 rounded-full"
                  style={{ backgroundColor: c.color ?? 'currentColor' }}
                />
                <span>{c.title}</span>
                {c.account && <span className="text-xs text-muted">{c.account}</span>}
              </label>
            ))}
          </fieldset>
        )}

        <Reminders values={values} locked={locked} save={save} />
      </div>
    </section>
  )
}

function Status({
  state,
  asking,
  onAsk,
  onRecheck,
}: {
  state: CalendarState
  asking: boolean
  onAsk: () => Promise<void>
  onRecheck: () => unknown
}) {
  const button =
    'rounded-md border border-border px-3 py-1 text-xs font-medium hover:bg-accent-soft disabled:opacity-50'
  switch (state.status) {
    case 'granted':
      return <p className="text-xs text-muted">Calendar access is allowed.</p>
    case 'not_asked':
      return (
        <div className="flex items-center gap-3 text-xs text-muted">
          <span>macOS will ask once whether Stenivo may read your calendar.</span>
          <button type="button" className={button} disabled={asking} onClick={() => void onAsk()}>
            {asking ? 'Waiting for macOS…' : 'Allow calendar access'}
          </button>
        </div>
      )
    case 'denied':
    case 'restricted':
      return (
        <div role="alert" className="space-y-1.5 text-xs">
          <p>
            macOS doesn't allow Stenivo to read your calendar. Open{' '}
            <span className="font-medium">
              System Settings › Privacy &amp; Security › Calendars
            </span>{' '}
            and give Stenivo full access (when running from a terminal, the terminal app), then
            check again.
          </p>
          <button type="button" className={button} onClick={() => void onRecheck()}>
            Check again
          </button>
        </div>
      )
    default:
      return (
        <p role="alert" className="text-xs">
          This Mac's calendar isn't available to Stenivo.
        </p>
      )
  }
}

const LEADS = [
  { value: 0, label: 'When it starts' },
  { value: 1, label: '1 minute before' },
  { value: 2, label: '2 minutes before' },
  { value: 5, label: '5 minutes before' },
] as const

/** M20 (D56): ask to record when a calendar meeting starts; greyed out while the calendar is off. */
function Reminders({
  values,
  locked,
  save,
}: {
  values: UserSettings
  locked: Set<string>
  save: (patch: Partial<UserSettings>) => Promise<unknown>
}) {
  const off = !values.calendar_enabled
  return (
    <div className={`space-y-2 border-t border-border pt-3 ${off ? 'opacity-60' : ''}`}>
      <label className="flex items-start gap-2 text-sm">
        <input
          type="checkbox"
          className="mt-0.5"
          checked={values.start_reminders}
          disabled={off || locked.has('start_reminders')}
          onChange={(e) => void save({ start_reminders: e.target.checked }).catch(() => undefined)}
        />
        <span>
          <span className="font-medium">Remind me to record when a calendar meeting starts</span>
          <span className="block text-xs text-muted">
            For events with other people or a video link. Stenivo asks and never records on its own;
            the notification doesn't show the meeting's title or names.
          </span>
        </span>
      </label>
      <label className="flex items-center gap-2 text-sm">
        <span>Remind me</span>
        <select
          value={values.reminder_lead_minutes}
          disabled={off || !values.start_reminders || locked.has('reminder_lead_minutes')}
          onChange={(e) =>
            void save({
              reminder_lead_minutes: Number(
                e.target.value,
              ) as UserSettings['reminder_lead_minutes'],
            }).catch(() => undefined)
          }
          className="rounded-md border border-border bg-surface px-2 py-1 text-sm"
        >
          {LEADS.map((l) => (
            <option key={l.value} value={l.value}>
              {l.label}
            </option>
          ))}
        </select>
      </label>
    </div>
  )
}
