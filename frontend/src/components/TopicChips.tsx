import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Tags, X } from 'lucide-react'
import { useId, useState } from 'react'
import { Link } from 'react-router'

import {
  getMeetingTopics,
  listTopics,
  scanError,
  scanMeetingTopics,
  setMeetingTopics,
} from '../lib/topics'
import type { MeetingTopics } from '../lib/types'

/** Checks for topics while the scan after the summary may still be running (~1 minute). */
const POLL_MS = 3000
const POLL_TIMES = 20

/** A finished meeting's topics (M18): links to each topic, remove, add, retry. */
export function TopicChips({ meetingId }: { meetingId: string }) {
  const client = useQueryClient()
  const listId = useId()
  const [adding, setAdding] = useState(false)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const topics = useQuery({
    queryKey: ['meeting-topics', meetingId],
    queryFn: () => getMeetingTopics(meetingId),
    refetchInterval: (q) =>
      (q.state.data?.scan === null || q.state.data?.busy) && q.state.dataUpdateCount < POLL_TIMES
        ? POLL_MS
        : false,
  })
  const all = useQuery({
    queryKey: ['topics', 0],
    queryFn: () => listTopics(0),
    enabled: adding,
  })

  const change = async (call: () => Promise<MeetingTopics>) => {
    setBusy(true)
    setError(null)
    try {
      client.setQueryData(['meeting-topics', meetingId], await call())
      await client.invalidateQueries({ queryKey: ['topics'] })
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const data = topics.data
  if (!data) return null
  const ids = data.topics.map((t) => t.id)

  const remove = (id: number) =>
    void change(() =>
      setMeetingTopics(
        meetingId,
        ids.filter((t) => t !== id),
      ),
    )

  const add = async (event: React.FormEvent) => {
    event.preventDefault()
    const wanted = name.trim()
    if (!wanted) return
    const existing = all.data?.topics.find((t) => t.name.toLowerCase() === wanted.toLowerCase())
    const ok = await change(() =>
      existing
        ? setMeetingTopics(meetingId, [...ids, existing.id])
        : setMeetingTopics(meetingId, ids, [wanted]),
    )
    if (ok) {
      setName('')
      setAdding(false)
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5 text-sm" aria-label="Topics" role="group">
      <Tags aria-hidden className="size-4 text-muted" />
      {data.topics.map((t) => (
        <span
          key={t.id}
          className="inline-flex items-center gap-1 rounded-full border border-border bg-surface py-0.5 pr-1 pl-2.5"
        >
          <Link to={`/topics/${t.id}`} className="hover:text-accent hover:underline">
            {t.name}
          </Link>
          <button
            type="button"
            aria-label={`Remove topic ${t.name}`}
            title="Remove from this meeting"
            disabled={busy}
            onClick={() => remove(t.id)}
            className="rounded-full p-0.5 text-muted hover:bg-bg hover:text-recording"
          >
            <X aria-hidden className="size-3" />
          </button>
        </span>
      ))}
      {data.busy && <span className="text-xs text-muted">Finding topics…</span>}
      {!data.busy && data.topics.length === 0 && data.scan?.status === 'done' && (
        <span className="text-xs text-muted">No topics</span>
      )}
      {!data.busy && data.scan?.status === 'failed' && (
        <span className="text-xs text-muted">
          Topics couldn't be found: {scanError(data.scan.error)}.{' '}
          <button
            type="button"
            disabled={busy}
            onClick={() => void change(() => scanMeetingTopics(meetingId))}
            className="text-accent underline"
          >
            Retry
          </button>
        </span>
      )}
      {adding ? (
        <form onSubmit={(e) => void add(e)} className="inline-flex items-center gap-1">
          <label className="sr-only" htmlFor={`${listId}-name`}>
            Topic name
          </label>
          <input
            id={`${listId}-name`}
            autoFocus
            list={listId}
            value={name}
            maxLength={60}
            placeholder="Topic"
            onChange={(e) => setName(e.target.value)}
            onKeyDown={(e) => e.key === 'Escape' && setAdding(false)}
            className="w-40 rounded-md border border-border bg-surface px-2 py-0.5 text-sm"
          />
          <datalist id={listId}>
            {all.data?.topics
              .filter((t) => !ids.includes(t.id))
              .map((t) => (
                <option key={t.id} value={t.name} />
              ))}
          </datalist>
          <button
            type="submit"
            disabled={busy || !name.trim()}
            className="rounded-md border border-border px-2 py-0.5 text-xs disabled:opacity-40"
          >
            Add
          </button>
          <button
            type="button"
            onClick={() => setAdding(false)}
            className="px-1 text-xs text-muted hover:text-text"
          >
            Cancel
          </button>
        </form>
      ) : (
        <button
          type="button"
          onClick={() => setAdding(true)}
          className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs text-muted hover:bg-accent-soft hover:text-text"
        >
          <Plus aria-hidden className="size-3" /> Add topic
        </button>
      )}
      {error && (
        <span role="alert" className="text-xs text-recording">
          {error}
        </span>
      )}
    </div>
  )
}
