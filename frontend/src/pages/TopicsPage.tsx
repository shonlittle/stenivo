import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { formatDateTime } from '../lib/format'
import {
  listTopics,
  scanError,
  scanMeetingTopics,
  startBackfill,
  stopBackfill,
} from '../lib/topics'

/** Every topic across meetings (M18, D44), and the meetings still without topics. */
export function TopicsPage() {
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const all = params.get('all') === '1'
  const [busy, setBusy] = useState(false)
  const [retrying, setRetrying] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const topics = useQuery({
    queryKey: ['topics', all ? 0 : 2],
    queryFn: () => listTopics(all ? 0 : 2),
    refetchInterval: (q) => (q.state.data?.backfill.running ? 2000 : false),
  })

  const act = async (call: () => Promise<unknown>) => {
    setBusy(true)
    setError(null)
    try {
      await call()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
      await client.invalidateQueries({ queryKey: ['topics'] })
    }
  }

  const retry = async (meetingId: string) => {
    setRetrying(meetingId)
    await act(async () => {
      await scanMeetingTopics(meetingId)
      await client.invalidateQueries({ queryKey: ['meeting-topics', meetingId] })
    })
    setRetrying(null)
  }

  const data = topics.data
  const backfill = data?.backfill

  return (
    <section className="mx-auto max-w-4xl">
      <h1 className="text-xl font-semibold tracking-tight">Topics</h1>
      <p className="mt-1 text-sm text-muted">
        Subjects that come up across meetings. Stenivo labels each meeting with its topics after the
        summary is written, from its summary and notes.
      </p>

      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={!all}
            onChange={(e) => setParams(e.target.checked ? {} : { all: '1' }, { replace: true })}
          />
          In 2 or more meetings
        </label>
        {data && !all && data.hidden > 0 && (
          <span className="text-muted">
            {data.hidden} more {data.hidden === 1 ? 'topic is' : 'topics are'} in one meeting only
          </span>
        )}
      </div>

      {(error || topics.isError) && (
        <p role="alert" className="mt-3 text-sm text-recording">
          {error ?? topics.error?.message}
        </p>
      )}

      {backfill?.running ? (
        <div
          role="status"
          className="mt-4 flex items-center gap-3 rounded-lg border border-border bg-surface px-4 py-3 text-sm"
        >
          <Loader2 aria-hidden className="size-4 animate-spin text-muted" />
          <span className="flex-1">
            Finding topics… {backfill.done} of {backfill.total} meetings
            {backfill.failed > 0 && ` (${backfill.failed} failed)`}
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void act(stopBackfill)}
            className="rounded-md border border-border px-3 py-1"
          >
            Stop
          </button>
        </div>
      ) : (
        data &&
        data.untagged > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-3 rounded-lg border border-border bg-surface px-4 py-3 text-sm">
            <span className="flex-1">
              {data.untagged} finished {data.untagged === 1 ? 'meeting has' : 'meetings have'} no
              topics yet. Finding them makes one AI call per meeting, oldest first.
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={() => void act(startBackfill)}
              className="rounded-md bg-accent px-3 py-1 text-white disabled:opacity-40"
            >
              Find topics
            </button>
          </div>
        )
      )}
      {backfill && !backfill.running && backfill.total > 0 && (
        <p role="status" className="mt-2 text-sm text-muted">
          {backfill.stopped ? 'Stopped' : 'Done'}: {backfill.done} of {backfill.total} meetings
          looked at{backfill.failed > 0 && `, ${backfill.failed} failed`}.
          {backfill.message && ` ${backfill.message}`}
        </p>
      )}

      {data && data.failed.length > 0 && (
        <div className="mt-4 rounded-lg border border-border bg-surface px-4 py-3 text-sm">
          <h2 className="font-medium">Topics couldn't be found for</h2>
          <ul className="mt-1 space-y-1">
            {data.failed.map((f) => (
              <li key={f.meeting_id} className="flex flex-wrap items-baseline gap-x-2">
                <Link to={`/meetings/${f.meeting_id}`} className="hover:underline">
                  {f.meeting_title}
                </Link>
                <span className="text-xs text-muted">{scanError(f.error)}</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void retry(f.meeting_id)}
                  aria-label={`Retry ${f.meeting_title}`}
                  className="text-xs text-accent underline disabled:opacity-40"
                >
                  {retrying === f.meeting_id ? 'Retrying…' : 'Retry'}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {data && data.topics.length === 0 && (
        <p className="mt-10 text-center text-sm text-muted">
          {all || data.hidden === 0
            ? 'No topics yet. They appear once meetings have finished.'
            : 'No topic has come up in two meetings yet.'}
        </p>
      )}

      <ul className="mt-4 divide-y divide-border rounded-lg border border-border bg-surface empty:hidden">
        {data?.topics.map((t) => (
          <li key={t.id} className="flex items-baseline gap-3 px-4 py-3">
            <div className="min-w-0 flex-1">
              <Link
                to={`/topics/${t.id}`}
                className="font-medium hover:text-accent hover:underline"
              >
                {t.name}
              </Link>
              {t.description && <p className="mt-0.5 text-sm text-muted">{t.description}</p>}
            </div>
            <span className="shrink-0 text-right text-xs text-muted">
              {t.meetings} {t.meetings === 1 ? 'meeting' : 'meetings'}
              {t.last_date && (
                <>
                  <br />
                  last {formatDateTime(t.last_date)}
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
    </section>
  )
}
