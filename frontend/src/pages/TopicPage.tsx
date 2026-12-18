import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'

import { ConfirmDialog } from '../components/ConfirmDialog'
import { formatDay } from '../lib/actionItems'
import { formatDateTime } from '../lib/format'
import { deleteTopic, getTopic, listTopics, mergeTopic, updateTopic } from '../lib/topics'
import type { TopicDetail, TopicMeeting, TopicNote } from '../lib/types'

const field = 'rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm'

/** One topic across meetings (M18, D44): what was decided, asked and assigned. */
export function TopicPage() {
  const { id } = useParams()
  const topicId = Number(id)
  const topic = useQuery({
    queryKey: ['topic', topicId],
    queryFn: () => getTopic(topicId),
    enabled: Number.isInteger(topicId),
  })

  if (topic.isError) {
    return (
      <section className="mx-auto max-w-4xl">
        <p role="alert" className="text-sm text-recording">
          {topic.error.message}
        </p>
        <Link to="/topics" className="mt-2 inline-block text-sm text-accent underline">
          All topics
        </Link>
      </section>
    )
  }
  if (!topic.data) return null
  return <TopicView key={topic.data.id} topic={topic.data} />
}

function TopicView({ topic }: { topic: TopicDetail }) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(topic.name)
  const [description, setDescription] = useState(topic.description)
  const [into, setInto] = useState('')
  const [confirm, setConfirm] = useState<'merge' | 'delete' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const others = useQuery({ queryKey: ['topics', 0], queryFn: () => listTopics(0) })
  const target = others.data?.topics.find((t) => String(t.id) === into)

  const run = async (call: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await call()
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setBusy(false)
      setConfirm(null)
    }
  }

  const save = async (event: React.FormEvent) => {
    event.preventDefault()
    const ok = await run(async () => {
      const saved = await updateTopic(topic.id, {
        name: name.trim(),
        description: description.trim(),
      })
      client.setQueryData(['topic', topic.id], saved)
      await client.invalidateQueries({ queryKey: ['topics'] })
      await client.invalidateQueries({ queryKey: ['meeting-topics'] })
    })
    if (ok) setEditing(false)
  }

  const merge = () =>
    void run(async () => {
      if (!target) return
      await mergeTopic(topic.id, target.id)
      client.removeQueries({ queryKey: ['topic', topic.id] })
      await client.invalidateQueries({ queryKey: ['topics'] })
      await client.invalidateQueries({ queryKey: ['meeting-topics'] })
      void navigate(`/topics/${target.id}`, { replace: true })
    })

  const remove = () =>
    void run(async () => {
      await deleteTopic(topic.id)
      client.removeQueries({ queryKey: ['topic', topic.id] })
      await client.invalidateQueries({ queryKey: ['topics'] })
      await client.invalidateQueries({ queryKey: ['meeting-topics'] })
      void navigate('/topics', { replace: true })
    })

  return (
    <section className="mx-auto max-w-4xl">
      <Link to="/topics" className="text-sm text-muted hover:underline">
        ← All topics
      </Link>

      {editing ? (
        <form onSubmit={(e) => void save(e)} className="mt-2 space-y-2">
          <label className="block">
            <span className="text-sm font-medium">Name</span>
            <input
              className={`${field} mt-1 w-full`}
              value={name}
              maxLength={60}
              required
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label className="block">
            <span className="text-sm font-medium">Description</span>
            <input
              className={`${field} mt-1 w-full`}
              value={description}
              maxLength={200}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <div className="flex gap-2">
            <button
              type="submit"
              disabled={busy || !name.trim()}
              className="inline-flex items-center gap-1 rounded-md bg-accent px-3 py-1 text-sm text-white disabled:opacity-40"
            >
              <Check aria-hidden className="size-4" /> Save
            </button>
            <button
              type="button"
              onClick={() => {
                setEditing(false)
                setName(topic.name)
                setDescription(topic.description)
              }}
              className="rounded-md border border-border px-3 py-1 text-sm"
            >
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <div className="mt-2 flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h1 className="text-xl font-semibold tracking-tight">{topic.name}</h1>
            {topic.description && <p className="mt-0.5 text-sm text-muted">{topic.description}</p>}
          </div>
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="inline-flex items-center gap-1 rounded-md border border-border px-2.5 py-1 text-sm"
          >
            <Pencil aria-hidden className="size-3.5" /> Rename
          </button>
          <button
            type="button"
            aria-label="Delete topic"
            title="Delete topic"
            onClick={() => setConfirm('delete')}
            className="rounded-md border border-border p-1.5 text-muted hover:text-recording"
          >
            <Trash2 aria-hidden className="size-4" />
          </button>
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
        <label htmlFor="merge-into" className="text-muted">
          Merge into
        </label>
        <select
          id="merge-into"
          className={field}
          value={into}
          onChange={(e) => setInto(e.target.value)}
        >
          <option value="">Choose a topic…</option>
          {others.data?.topics
            .filter((t) => t.id !== topic.id)
            .map((t) => (
              <option key={t.id} value={t.id}>
                {t.name}
              </option>
            ))}
        </select>
        <button
          type="button"
          disabled={!target || busy}
          onClick={() => setConfirm('merge')}
          className="rounded-md border border-border px-3 py-1 disabled:opacity-40"
        >
          Merge
        </button>
      </div>

      {error && (
        <p role="alert" className="mt-3 text-sm text-recording">
          {error}
        </p>
      )}

      <h2 className="mt-6 text-base font-semibold">
        {topic.meetings.length} {topic.meetings.length === 1 ? 'meeting' : 'meetings'}
      </h2>
      {topic.meetings.length === 0 && (
        <p className="mt-2 text-sm text-muted">No meetings have this topic any more.</p>
      )}
      <ol className="mt-2 space-y-3">
        {topic.meetings.map((m) => (
          <MeetingCard key={m.id} meeting={m} />
        ))}
      </ol>

      <ConfirmDialog
        open={confirm === 'merge'}
        title="Merge these topics?"
        confirmLabel="Merge"
        busy={busy}
        onConfirm={merge}
        onCancel={() => setConfirm(null)}
      >
        <p>
          The meetings of <strong className="text-text">{topic.name}</strong> move to{' '}
          <strong className="text-text">{target?.name}</strong>, and {topic.name} is deleted.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === 'delete'}
        title="Delete this topic?"
        confirmLabel="Delete"
        danger
        busy={busy}
        onConfirm={remove}
        onCancel={() => setConfirm(null)}
      >
        <p>
          <strong className="text-text">{topic.name}</strong> is removed from its meetings. The
          meetings and their notes stay.
        </p>
      </ConfirmDialog>
    </section>
  )
}

function MeetingCard({ meeting }: { meeting: TopicMeeting }) {
  const empty =
    meeting.decisions.length + meeting.open_questions.length + meeting.action_items.length === 0
  return (
    <li className="rounded-lg border border-border bg-surface px-4 py-3">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <Link
          to={`/meetings/${meeting.id}`}
          className="font-medium hover:text-accent hover:underline"
        >
          {meeting.title}
        </Link>
        <time dateTime={meeting.when} className="text-xs text-muted">
          {formatDateTime(meeting.when)}
        </time>
        {meeting.source === 'user' && <span className="text-xs text-muted">added by you</span>}
      </div>
      {empty && <p className="mt-1 text-sm text-muted">No decisions, questions or tasks cited.</p>}
      <Notes title="Decisions" notes={meeting.decisions} />
      <Notes title="Open questions" notes={meeting.open_questions} />
      <Notes title="Action items" notes={meeting.action_items} />
    </li>
  )
}

function Notes({ title, notes }: { title: string; notes: TopicNote[] }) {
  if (notes.length === 0) return null
  return (
    <div className="mt-2">
      <h3 className="text-xs font-medium tracking-wide text-muted uppercase">{title}</h3>
      <ul className="mt-1 space-y-0.5 text-sm">
        {notes.map((n) => (
          <li key={n.note_id} className={n.status === 'done' ? 'text-muted line-through' : ''}>
            {n.text}
            {n.owner && <span className="text-muted"> — {n.owner}</span>}
            {(n.due_date ?? n.due_text) && (
              <span className="text-muted">
                , {n.due_date ? formatDay(n.due_date) : n.due_text}
              </span>
            )}
            {n.status && n.status !== 'open' && (
              <span className="ml-1 rounded-full border border-border px-1.5 text-xs text-muted no-underline">
                {n.status}
              </span>
            )}
            {n.resolution && <span className="text-muted"> → {n.resolution}</span>}
          </li>
        ))}
      </ul>
    </div>
  )
}
