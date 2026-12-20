import { useQuery } from '@tanstack/react-query'
import { CalendarDays, Users, Video } from 'lucide-react'
import { Link } from 'react-router'

import { getUpcoming, timeRange } from '../lib/calendar'
import type { UpcomingEvent, UpcomingList } from '../lib/types'

const DAYS: [UpcomingEvent['day'], string][] = [
  ['now', 'Happening now'],
  ['today', 'Later today'],
  ['tomorrow', 'Tomorrow'],
]

/** Why the list is empty, when the calendar wasn't read (null: say nothing). */
function reasonText(reason: UpcomingList['reason']): string | null {
  switch (reason) {
    case 'not_asked':
      return 'Stenivo needs permission to read your calendar.'
    case 'denied':
    case 'restricted':
      return 'Calendar access is turned off for Stenivo in macOS.'
    case 'unavailable':
      return "This Mac's calendar isn't available to Stenivo."
    case 'error':
      return "Your calendar couldn't be read just now."
    default:
      return null
  }
}

/**
 * New meeting's Upcoming list (M19, D52): today's and tomorrow's events from
 * the Mac's Calendar. Picking one fills the form; nothing starts by itself.
 */
export function UpcomingEvents({
  enabled,
  picked,
  onPick,
}: {
  enabled: boolean
  picked: string | null
  onPick: (event: UpcomingEvent) => void
}) {
  const upcoming = useQuery({
    queryKey: ['calendar-upcoming'],
    queryFn: getUpcoming,
    enabled,
    refetchInterval: 60_000,
  })
  if (!enabled || upcoming.isError || !upcoming.data || upcoming.data.reason === 'off') return null

  const { events, reason } = upcoming.data
  const why = reasonText(reason)
  return (
    <section aria-labelledby="upcoming-heading" className="mt-6 space-y-2">
      <h2 id="upcoming-heading" className="flex items-center gap-1.5 text-sm font-medium">
        <CalendarDays aria-hidden className="size-4 text-muted" /> Upcoming
      </h2>
      {why ? (
        <p className="text-xs text-muted">
          {why}{' '}
          <Link to="/settings#calendar" className="text-accent underline-offset-2 hover:underline">
            Calendar settings
          </Link>
        </p>
      ) : events.length === 0 ? (
        <p className="text-xs text-muted">Nothing else on your calendar today or tomorrow.</p>
      ) : (
        DAYS.map(([day, label]) => {
          const group = events.filter((e) => e.day === day)
          if (group.length === 0) return null
          return (
            <div key={day} className="space-y-1">
              <h3 className="text-xs font-medium text-muted uppercase">{label}</h3>
              <ul className="space-y-1">
                {group.map((event) => (
                  <li key={event.id}>
                    <EventRow
                      event={event}
                      picked={picked === event.id}
                      onPick={() => onPick(event)}
                    />
                  </li>
                ))}
              </ul>
            </div>
          )
        })
      )}
    </section>
  )
}

function EventRow({
  event,
  picked,
  onPick,
}: {
  event: UpcomingEvent
  picked: boolean
  onPick: () => void
}) {
  const others = event.attendees.filter((a) => !a.me).length
  return (
    <button
      type="button"
      onClick={onPick}
      aria-pressed={picked}
      className={`flex w-full items-center gap-3 rounded-md border px-3 py-2 text-left text-sm ${
        picked ? 'border-accent bg-accent-soft' : 'border-border bg-surface hover:bg-accent-soft'
      }`}
    >
      <span className="w-36 shrink-0 text-xs whitespace-nowrap text-muted tabular-nums">
        {timeRange(event.start, event.end)}
      </span>
      <span className="min-w-0 flex-1 truncate font-medium">{event.title}</span>
      {others > 0 && (
        <span className="inline-flex items-center gap-1 text-xs text-muted">
          <Users aria-hidden className="size-3.5" />
          {others === 1 ? '1 person' : `${others} people`}
        </span>
      )}
      {event.join_url && <Video aria-label="Has a video link" className="size-4 text-muted" />}
    </button>
  )
}
