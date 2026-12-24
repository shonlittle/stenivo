import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { Search, Trash2, Users } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { ConfirmDialog } from '../components/ConfirmDialog'
import { STATUS_LABELS, formatDateTime, formatDuration, meetingPath } from '../lib/format'
import { getActiveImport, importPercent } from '../lib/imports'
import { deleteMeeting, listMeetings } from '../lib/meetings'
import { listTopics } from '../lib/topics'
import {
  MEETING_TYPES,
  type MeetingListItem,
  type MeetingQuery,
  type MeetingStatus,
  type MeetingType,
  type SortField,
} from '../lib/types'

const PAGE_SIZE = 25
const field = 'rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm'

const SORTS: [string, string][] = [
  ['', 'Best match / newest'],
  ['created_at:desc', 'Newest first'],
  ['created_at:asc', 'Oldest first'],
  ['title:asc', 'Title A–Z'],
  ['duration:desc', 'Longest first'],
]

const LIVE = new Set<MeetingStatus>(['recording', 'paused', 'finalizing', 'importing'])

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return debounced
}

/** Dates from <input type="date"> as the start / end of that local day. */
function dayBound(day: string, end: boolean): string | undefined {
  if (!day) return undefined
  const date = new Date(`${day}T${end ? '23:59:59.999' : '00:00:00'}`)
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString()
}

export function HistoryPage() {
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [text, setText] = useState(params.get('q') ?? '')
  const q = useDebounced(text.trim(), 250)
  const [pending, setPending] = useState<MeetingListItem | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const type = params.get('type') ?? ''
  const status = params.get('status') ?? ''
  const sort = params.get('sort') ?? ''
  const from = params.get('from') ?? ''
  const to = params.get('to') ?? ''
  const topic = params.get('topic') ?? ''
  const page = Math.max(0, Number(params.get('page') ?? 0) || 0)

  const update = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    if (!('page' in changes)) next.delete('page')
    setParams(next, { replace: true })
  }

  useEffect(() => {
    if (q === (params.get('q') ?? '')) return
    const next = new URLSearchParams(params)
    if (q) next.set('q', q)
    else next.delete('q')
    next.delete('page')
    setParams(next, { replace: true })
  }, [q, params, setParams])

  const [sortField, order] = sort.split(':') as [SortField | '', 'asc' | 'desc' | undefined]
  const query: MeetingQuery = {
    q: q || undefined,
    meeting_type: (type || undefined) as MeetingType | undefined,
    status: (status || undefined) as MeetingStatus | undefined,
    date_from: dayBound(from, false),
    date_to: dayBound(to, true),
    topic_id: topic ? Number(topic) : undefined,
    sort: sortField || undefined,
    order,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  }
  const topics = useQuery({ queryKey: ['topics', 1], queryFn: () => listTopics(1) })
  const meetings = useQuery({
    queryKey: ['meetings', query],
    queryFn: () => listMeetings(query),
    placeholderData: keepPreviousData,
    refetchInterval: (query) =>
      query.state.data?.items.some((m) => m.status === 'importing') ? 5000 : false,
  })
  const importing = useQuery({
    queryKey: ['active-import'],
    queryFn: getActiveImport,
    enabled: meetings.data?.items.some((m) => m.status === 'importing') ?? false,
    refetchInterval: 3000,
  })

  const remove = async () => {
    if (!pending) return
    setDeleting(true)
    setError(null)
    try {
      await deleteMeeting(pending.id)
      client.removeQueries({ queryKey: ['meeting', pending.id] })
      await client.invalidateQueries({ queryKey: ['meetings'] })
      setPending(null)
    } catch (e) {
      setError((e as Error).message)
      setPending(null)
    } finally {
      setDeleting(false)
    }
  }

  const data = meetings.data
  const filtered = Boolean(q || type || status || from || to || topic)
  const pages = data ? Math.ceil(data.total / PAGE_SIZE) : 0

  return (
    <section className="mx-auto max-w-4xl">
      <h1 className="text-xl font-semibold tracking-tight">Meeting History</h1>

      <div className="mt-4 flex flex-wrap items-end gap-2">
        <label className="relative min-w-56 flex-1">
          <span className="sr-only">Search meetings</span>
          <Search aria-hidden className="absolute top-2.5 left-2.5 size-4 text-muted" />
          <input
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Search titles, people, notes and transcripts"
            maxLength={200}
            className={`${field} w-full pl-8`}
          />
        </label>
        <select
          aria-label="Meeting type"
          className={field}
          value={type}
          onChange={(e) => update({ type: e.target.value })}
        >
          <option value="">All types</option>
          {MEETING_TYPES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <select
          aria-label="Status"
          className={field}
          value={status}
          onChange={(e) => update({ status: e.target.value })}
        >
          <option value="">Any status</option>
          {Object.entries(STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        {(topics.data?.topics.length ?? 0) > 0 && (
          <select
            aria-label="Topic"
            className={field}
            value={topic}
            onChange={(e) => update({ topic: e.target.value })}
          >
            <option value="">Any topic</option>
            {topics.data?.topics.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
          </select>
        )}
        <select
          aria-label="Sort"
          className={field}
          value={sort}
          onChange={(e) => update({ sort: e.target.value })}
        >
          {SORTS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted">
        <label className="flex items-center gap-1.5">
          From
          <input
            type="date"
            className={field}
            value={from}
            onChange={(e) => update({ from: e.target.value })}
          />
        </label>
        <label className="flex items-center gap-1.5">
          to
          <input
            type="date"
            className={field}
            value={to}
            onChange={(e) => update({ to: e.target.value })}
          />
        </label>
        {filtered && (
          <button
            type="button"
            className="ml-1 underline hover:text-text"
            onClick={() => {
              setText('')
              setParams(new URLSearchParams(), { replace: true })
            }}
          >
            Clear filters
          </button>
        )}
        {data && (
          <span className="ml-auto" role="status">
            {data.total} {data.total === 1 ? 'meeting' : 'meetings'}
          </span>
        )}
      </div>

      {(error || meetings.isError) && (
        <p role="alert" className="mt-3 text-sm text-recording">
          {error ?? meetings.error?.message}
        </p>
      )}

      {data && data.items.length === 0 && (
        <p className="mt-10 text-center text-sm text-muted">
          {filtered ? (
            'No meetings match.'
          ) : (
            <>
              No meetings yet.{' '}
              <Link to="/meetings/new" className="text-accent underline">
                Start one
              </Link>
              .
            </>
          )}
        </p>
      )}

      <ul className="mt-4 divide-y divide-border rounded-lg border border-border bg-surface empty:hidden">
        {data?.items.map((m) => (
          <li key={m.id} className="flex items-start gap-3 px-4 py-3">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <Link
                  to={meetingPath(m.id, m.status)}
                  className="truncate font-medium hover:text-accent hover:underline"
                >
                  {m.title}
                </Link>
                {m.status !== 'completed' && (
                  <span className="rounded-full border border-border px-1.5 text-xs text-muted">
                    {STATUS_LABELS[m.status]}
                    {m.status === 'importing' &&
                      importing.data?.meeting_id === m.id &&
                      ` ${importPercent(importing.data.progress.position_ms, importing.data.progress.duration_ms)}%`}
                  </span>
                )}
              </div>
              <div className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted">
                <time dateTime={m.started_at ?? m.created_at}>
                  {formatDateTime(m.started_at ?? m.created_at)}
                </time>
                <span>{formatDuration(m.duration_ms)}</span>
                <span>{MEETING_TYPES.find(([v]) => v === m.meeting_type)?.[1]}</span>
                {m.participants.length > 0 && (
                  <span className="inline-flex items-center gap-1">
                    <Users aria-hidden className="size-3" />
                    {m.participants.join(', ')}
                  </span>
                )}
              </div>
              {m.summary_preview && (
                <p className="mt-1 line-clamp-2 text-sm text-muted">{m.summary_preview}</p>
              )}
            </div>
            <button
              type="button"
              aria-label={`Delete ${m.title}`}
              title={
                m.status === 'importing'
                  ? 'Open it to cancel the import'
                  : LIVE.has(m.status)
                    ? 'Finish the meeting first'
                    : 'Delete'
              }
              disabled={LIVE.has(m.status)}
              onClick={() => setPending(m)}
              className="rounded p-1.5 text-muted hover:bg-bg hover:text-recording disabled:opacity-30"
            >
              <Trash2 aria-hidden className="size-4" />
            </button>
          </li>
        ))}
      </ul>

      {pages > 1 && (
        <nav aria-label="Pages" className="mt-3 flex items-center justify-center gap-3 text-sm">
          <button
            type="button"
            disabled={page === 0}
            onClick={() => update({ page: String(page - 1) })}
            className="rounded-md border border-border px-3 py-1 disabled:opacity-40"
          >
            Previous
          </button>
          <span className="text-muted">
            Page {page + 1} of {pages}
          </span>
          <button
            type="button"
            disabled={page + 1 >= pages}
            onClick={() => update({ page: String(page + 1) })}
            className="rounded-md border border-border px-3 py-1 disabled:opacity-40"
          >
            Next
          </button>
        </nav>
      )}

      <ConfirmDialog
        open={pending !== null}
        title="Delete this meeting?"
        confirmLabel="Delete"
        danger
        busy={deleting}
        onConfirm={() => void remove()}
        onCancel={() => setPending(null)}
      >
        <p>
          <strong className="text-text">{pending?.title}</strong> — its transcript, notes, summary
          and any recorded audio are deleted from this Mac. This cannot be undone.
        </p>
      </ConfirmDialog>
    </section>
  )
}
