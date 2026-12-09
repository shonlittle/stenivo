import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, Loader2, MessageSquarePlus, Pencil, Send, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, useNavigate, useParams } from 'react-router'

import { ConfirmDialog } from '../components/ConfirmDialog'
import { formatClock } from '../lib/live'
import {
  NO_FILTERS,
  askThread,
  createThread,
  deleteThread,
  getThread,
  listThreads,
  patchThread,
} from '../lib/library'
import { MEETING_TYPES } from '../lib/types'
import type { LibraryMessage, MeetingType, ThreadFilters, ThreadView } from '../lib/types'

const MAX_QUESTION = 2000
const MAX_CHIPS = 4
const EXAMPLES = [
  'What did we decide about pricing?',
  'What have I promised to do?',
  'What was discussed last week?',
]

/** Ask across all finished meetings; each conversation is kept as a thread. */
export function AskPage() {
  const { threadId } = useParams()
  return (
    <div className="flex h-full min-h-0 gap-4">
      <ThreadList />
      <Conversation key={threadId ?? 'new'} threadId={threadId} />
    </div>
  )
}

function ThreadList() {
  const threads = useQuery({ queryKey: ['threads'], queryFn: listThreads })
  return (
    <nav aria-label="Conversations" className="flex w-56 shrink-0 flex-col gap-1 overflow-y-auto">
      <NavLink
        to="/ask"
        end
        className="mb-1 flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm hover:border-accent hover:text-accent"
      >
        <MessageSquarePlus aria-hidden className="size-4" />
        New conversation
      </NavLink>
      {threads.isError && (
        <p role="alert" className="text-sm text-recording">
          {threads.error.message}
        </p>
      )}
      {threads.data?.map((thread) => (
        <NavLink
          key={thread.id}
          to={`/ask/${thread.id}`}
          className={({ isActive }) =>
            `truncate rounded-md px-3 py-1.5 text-sm ${
              isActive
                ? 'bg-accent-soft font-medium text-accent'
                : 'text-muted hover:bg-accent-soft/60 hover:text-text'
            }`
          }
        >
          {thread.title}
        </NavLink>
      ))}
    </nav>
  )
}

function Conversation({ threadId }: { threadId?: string }) {
  const client = useQueryClient()
  const navigate = useNavigate()
  const thread = useQuery({
    queryKey: ['thread', threadId],
    queryFn: () => getThread(threadId ?? ''),
    enabled: Boolean(threadId),
  })
  const [newFilters, setNewFilters] = useState<ThreadFilters>(NO_FILTERS)
  const [draft, setDraft] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  // A thread created for a first question that then failed is reused on retry.
  const created = useRef<string | null>(null)
  const end = useRef<HTMLDivElement>(null)

  const filters = thread.data?.thread.filters ?? newFilters
  const messages = thread.data?.messages ?? []

  const ask = useMutation({
    mutationFn: async (question: string) => {
      let id = threadId ?? created.current
      if (!id) {
        id = (await createThread(newFilters)).thread.id
        created.current = id
        void client.invalidateQueries({ queryKey: ['threads'] })
      }
      return { id, exchange: await askThread(id, question) }
    },
    onSuccess: ({ id, exchange }) => {
      setDraft('')
      client.setQueryData<ThreadView>(['thread', id], (old) =>
        old ? { ...old, messages: [...old.messages, ...exchange] } : old,
      )
      void client.invalidateQueries({ queryKey: ['threads'] })
      if (!threadId) void navigate(`/ask/${id}`, { replace: true })
    },
  })

  const saveFilters = useMutation({
    mutationFn: (next: ThreadFilters) => patchThread(threadId ?? '', { filters: next }),
    onSuccess: (summary) => {
      client.setQueryData<ThreadView>(['thread', threadId], (old) =>
        old ? { ...old, thread: summary } : old,
      )
    },
  })

  const remove = useMutation({
    mutationFn: () => deleteThread(threadId ?? ''),
    onSuccess: () => {
      client.removeQueries({ queryKey: ['thread', threadId] })
      void client.invalidateQueries({ queryKey: ['threads'] })
      void navigate('/ask', { replace: true })
    },
  })

  const pending = ask.isPending ? ask.variables : null
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
  }, [messages.length, pending])

  const changeFilters = (next: ThreadFilters) => {
    if (threadId) saveFilters.mutate(next)
    else setNewFilters(next)
  }

  const submit = () => {
    const question = draft.trim()
    if (!question || ask.isPending) return
    ask.mutate(question)
  }

  if (threadId && thread.isError) {
    return (
      <p role="alert" className="text-recording">
        {thread.error.message}
      </p>
    )
  }

  return (
    <section aria-label="Ask your meetings" className="flex min-w-0 flex-1 flex-col">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border pb-3">
        {thread.data ? (
          <ThreadTitle
            id={thread.data.thread.id}
            title={thread.data.thread.title}
            onDelete={() => setConfirmDelete(true)}
            disabled={ask.isPending}
          />
        ) : (
          <h1 className="text-lg font-semibold">Ask your meetings</h1>
        )}
        <Filters value={filters} onChange={changeFilters} disabled={saveFilters.isPending} />
      </header>
      {saveFilters.isError && (
        <p role="alert" className="mt-1 text-sm text-recording">
          {saveFilters.error.message}
        </p>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto py-3" aria-live="polite">
        {!threadId && messages.length === 0 && !pending && (
          <div className="max-w-xl space-y-2 text-sm text-muted">
            <p>
              Ask about anything said in your finished meetings. Stenivo searches them, reads the
              best matches and answers only from what was said, with links to the lines.
            </p>
            <div className="flex flex-wrap gap-1.5">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  onClick={() => setDraft(example)}
                  className="rounded-full border border-border px-2.5 py-0.5 hover:border-accent hover:text-accent"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}
        <ol className="max-w-3xl space-y-4" aria-label="Questions and answers">
          {messages.map((message) => (
            <Message key={message.id} message={message} />
          ))}
          {pending && (
            <>
              <li className="ml-12 rounded-lg bg-accent-soft px-3 py-2 text-sm whitespace-pre-wrap">
                {pending}
              </li>
              <li role="status" className="flex items-center gap-2 text-sm text-muted">
                <Loader2 aria-hidden className="size-4 animate-spin" />
                Searching your meetings…
              </li>
            </>
          )}
        </ol>
        <div ref={end} />
      </div>

      <form
        className="max-w-3xl border-t border-border pt-2"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        {ask.isError && (
          <p role="alert" className="mb-1 text-sm text-recording">
            {ask.error.message}
          </p>
        )}
        <div className="flex items-end gap-2">
          <textarea
            aria-label="Your question"
            placeholder="Ask across your meetings…"
            rows={2}
            maxLength={MAX_QUESTION}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                submit()
              }
            }}
            className="min-h-0 flex-1 resize-none rounded-md border border-border bg-bg px-2 py-1.5 text-sm outline-none focus:border-accent"
          />
          <button
            type="submit"
            aria-label="Ask"
            disabled={ask.isPending || !draft.trim()}
            className="rounded-md bg-accent p-2 text-on-accent disabled:opacity-40"
          >
            <Send aria-hidden className="size-4" />
          </button>
        </div>
        <p className="mt-1 text-xs text-muted">
          Each question sends the matching parts of your meetings to the AI model. Conversations are
          kept on this Mac.
        </p>
      </form>

      <ConfirmDialog
        open={confirmDelete}
        title="Delete this conversation?"
        confirmLabel="Delete"
        danger
        busy={remove.isPending}
        onConfirm={() => remove.mutate()}
        onCancel={() => setConfirmDelete(false)}
      >
        <p>Its questions and answers are deleted. Your meetings stay.</p>
        {remove.isError && (
          <p role="alert" className="text-recording">
            {remove.error.message}
          </p>
        )}
      </ConfirmDialog>
    </section>
  )
}

function ThreadTitle({
  id,
  title,
  onDelete,
  disabled,
}: {
  id: string
  title: string
  onDelete: () => void
  disabled: boolean
}) {
  const client = useQueryClient()
  const [editing, setEditing] = useState<string | null>(null)
  const rename = useMutation({
    mutationFn: (next: string) => patchThread(id, { title: next }),
    onSuccess: (summary) => {
      client.setQueryData<ThreadView>(['thread', id], (old) =>
        old ? { ...old, thread: summary } : old,
      )
      void client.invalidateQueries({ queryKey: ['threads'] })
      setEditing(null)
    },
  })

  if (editing !== null) {
    const save = () => {
      const next = editing.trim()
      if (next && next !== title) rename.mutate(next)
      else setEditing(null)
    }
    return (
      <form
        className="flex min-w-0 flex-1 items-center gap-1"
        onSubmit={(e) => {
          e.preventDefault()
          save()
        }}
      >
        <input
          aria-label="Conversation name"
          value={editing}
          maxLength={200}
          autoFocus
          onChange={(e) => setEditing(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setEditing(null)
          }}
          className="min-w-0 flex-1 rounded-md border border-border bg-bg px-2 py-1 text-base outline-none focus:border-accent"
        />
        <button
          type="submit"
          aria-label="Save name"
          className="rounded-md p-1.5 hover:bg-accent-soft"
        >
          <Check aria-hidden className="size-4" />
        </button>
        <button
          type="button"
          aria-label="Cancel renaming"
          onClick={() => setEditing(null)}
          className="rounded-md p-1.5 hover:bg-accent-soft"
        >
          <X aria-hidden className="size-4" />
        </button>
        {rename.isError && (
          <span role="alert" className="text-sm text-recording">
            {rename.error.message}
          </span>
        )}
      </form>
    )
  }

  return (
    <div className="flex min-w-0 flex-1 items-center gap-1">
      <h1 className="truncate text-lg font-semibold">{title}</h1>
      <button
        type="button"
        aria-label="Rename conversation"
        onClick={() => setEditing(title)}
        className="rounded-md p-1.5 text-muted hover:bg-accent-soft hover:text-text"
      >
        <Pencil aria-hidden className="size-4" />
      </button>
      <button
        type="button"
        aria-label="Delete conversation"
        onClick={onDelete}
        disabled={disabled}
        className="rounded-md p-1.5 text-muted hover:bg-accent-soft hover:text-recording disabled:opacity-40"
      >
        <Trash2 aria-hidden className="size-4" />
      </button>
    </div>
  )
}

function Filters({
  value,
  onChange,
  disabled,
}: {
  value: ThreadFilters
  onChange: (next: ThreadFilters) => void
  disabled: boolean
}) {
  const field = 'rounded-md border border-border bg-bg px-2 py-1 text-sm disabled:opacity-60'
  return (
    <fieldset className="flex flex-wrap items-center gap-2 text-sm" disabled={disabled}>
      <legend className="sr-only">Which meetings to search</legend>
      <label className="flex items-center gap-1 text-muted">
        From
        <input
          type="date"
          aria-label="Search meetings from"
          value={value.date_from ?? ''}
          max={value.date_to ?? undefined}
          onChange={(e) => onChange({ ...value, date_from: e.target.value || null })}
          className={field}
        />
      </label>
      <label className="flex items-center gap-1 text-muted">
        to
        <input
          type="date"
          aria-label="Search meetings until"
          value={value.date_to ?? ''}
          min={value.date_from ?? undefined}
          onChange={(e) => onChange({ ...value, date_to: e.target.value || null })}
          className={field}
        />
      </label>
      <select
        aria-label="Meeting type to search"
        value={value.meeting_type ?? ''}
        onChange={(e) =>
          onChange({ ...value, meeting_type: (e.target.value || null) as MeetingType | null })
        }
        className={field}
      >
        <option value="">All meeting types</option>
        {MEETING_TYPES.map(([type, label]) => (
          <option key={type} value={type}>
            {label}
          </option>
        ))}
      </select>
    </fieldset>
  )
}

function Message({ message }: { message: LibraryMessage }) {
  if (message.role === 'user') {
    return (
      <li className="ml-12 rounded-lg bg-accent-soft px-3 py-2 text-sm whitespace-pre-wrap">
        {message.text}
      </li>
    )
  }
  const notes = [
    message.partial && 'More meetings matched than could be read; the best matches were used.',
    message.sources_deleted && 'A meeting this answer cited has since been deleted.',
  ].filter(Boolean)
  return (
    <li className="mr-12 text-sm" data-testid="library-answer">
      <p className={`whitespace-pre-wrap ${message.not_found ? 'text-muted italic' : ''}`}>
        {message.text}
      </p>
      {message.sources.length > 0 && (
        <ul className="mt-2 space-y-1 text-xs" aria-label="Sources">
          {message.sources.map((source) => {
            const cites = message.citations.filter((c) => c.meeting_id === source.meeting_id)
            return (
              <li key={source.meeting_id} className="flex flex-wrap items-center gap-1.5">
                <Link
                  to={`/meetings/${source.meeting_id}`}
                  className="font-medium text-text hover:text-accent hover:underline"
                >
                  {source.title}
                </Link>
                <span className="text-muted">{formatDay(source.date)}</span>
                {cites.slice(0, MAX_CHIPS).map((citation) => {
                  const clock = formatClock(citation.start_ms)
                  return (
                    <Link
                      key={citation.segment_id}
                      to={`/meetings/${citation.meeting_id}?segment=${citation.segment_id}`}
                      aria-label={`Open ${source.title} at ${clock}`}
                      className="rounded border border-border px-1 font-mono text-muted tabular-nums hover:border-accent hover:text-accent"
                    >
                      {clock}
                    </Link>
                  )
                })}
                {cites.length > MAX_CHIPS && (
                  <span className="text-muted">+{cites.length - MAX_CHIPS}</span>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {notes.map((note) => (
        <p key={String(note)} className="mt-1 text-xs text-muted">
          {note}
        </p>
      ))}
    </li>
  )
}

function formatDay(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}
