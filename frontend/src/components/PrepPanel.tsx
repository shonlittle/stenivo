import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, Loader2, NotebookPen, RefreshCw, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'

import { formatDay } from '../lib/actionItems'
import { formatDateTime } from '../lib/format'
import { discardPrep, getPrep, setRelatedExcluded, writePrep } from '../lib/prep'
import type { PrepActionItem, PrepBrief, PrepNote, PrepState } from '../lib/types'
import { ConfirmDialog } from './ConfirmDialog'

const button =
  'inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-accent-soft disabled:opacity-40'
const heading = 'text-sm font-semibold'

interface Props {
  meetingId: string
  /** Injected in tests; defaults to the clipboard. */
  copy?: (text: string) => Promise<void>
}

/** What is still open from earlier meetings with these people or this series (M16). */
export function PrepPanel({ meetingId, copy = (t) => navigator.clipboard.writeText(t) }: Props) {
  const client = useQueryClient()
  const key = ['prep', meetingId]
  const state = useQuery({ queryKey: key, queryFn: () => getPrep(meetingId) })
  const [writing, setWriting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmDiscard, setConfirmDiscard] = useState(false)

  const apply = (next: PrepState) => client.setQueryData(key, next)

  const write = async () => {
    setWriting(true)
    setError(null)
    try {
      apply(await writePrep(meetingId))
    } catch (e) {
      setError((e as Error).message)
      await client.invalidateQueries({ queryKey: key })
    } finally {
      setWriting(false)
    }
  }

  const toggle = async (relatedId: string, excluded: boolean) => {
    setError(null)
    try {
      apply(await setRelatedExcluded(meetingId, relatedId, excluded))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const discard = async () => {
    setConfirmDiscard(false)
    setError(null)
    try {
      await discardPrep(meetingId)
      await client.invalidateQueries({ queryKey: key })
    } catch (e) {
      setError((e as Error).message)
    }
  }

  if (state.isPending) return <p className="p-4 text-sm text-muted">Loading…</p>
  if (state.isError) {
    return (
      <p role="alert" className="p-4 text-sm text-recording">
        {state.error.message}
      </p>
    )
  }
  const data = state.data
  const titles = new Map(data.related.map((r) => [r.id, r.title]))

  return (
    <div className="h-full space-y-6 overflow-y-auto px-4 py-3">
      <p className="text-sm text-muted">
        What is still open from earlier meetings with these people or in this series. The lists are
        always current; the brief is written by AI from those meetings' summaries and notes.
      </p>

      {error && (
        <p role="alert" className="text-sm text-recording">
          {error}
        </p>
      )}

      <section aria-labelledby="prep-related" className="space-y-2">
        <h2 id="prep-related" className={heading}>
          Earlier meetings
        </h2>
        {data.related.length === 0 ? (
          <p className="text-sm text-muted">{data.reason}</p>
        ) : (
          <ul className="space-y-1.5">
            {data.related.map((r) => (
              <li key={r.id} className="flex flex-wrap items-baseline gap-x-2 text-sm">
                <Link
                  to={`/meetings/${r.id}`}
                  className={`font-medium hover:underline ${r.excluded ? 'text-muted line-through' : ''}`}
                >
                  {r.title}
                </Link>
                <span className="text-xs text-muted">
                  {formatDateTime(r.when)} · {r.reasons.join(', ')}
                </span>
                <button
                  type="button"
                  aria-pressed={r.excluded}
                  aria-label={`${r.excluded ? 'Include' : 'Leave out'} ${r.title}`}
                  onClick={() => void toggle(r.id, !r.excluded)}
                  className="ml-auto text-xs text-accent hover:underline"
                >
                  {r.excluded ? 'Include' : 'Leave out'}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      {data.related.length > 0 && (
        <section aria-labelledby="prep-brief" className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="prep-brief" className={heading}>
              Pick up from last time
            </h2>
            {data.ready && (
              <button
                type="button"
                disabled={writing || data.busy}
                onClick={() => void write()}
                className="ml-auto inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-on-accent disabled:opacity-40"
              >
                {data.brief ? (
                  <RefreshCw aria-hidden className="size-4" />
                ) : (
                  <NotebookPen aria-hidden className="size-4" />
                )}
                {data.brief ? 'Rewrite' : 'Write brief'}
              </button>
            )}
          </div>
          {!data.ready && <p className="text-sm text-muted">{data.reason}</p>}
          {writing ? (
            <p role="status" className="flex items-center gap-2 text-sm text-muted">
              <Loader2 aria-hidden className="size-4 animate-spin" /> Writing the brief…
            </p>
          ) : (
            data.brief && (
              <Brief
                brief={data.brief}
                stale={data.stale}
                titles={titles}
                copy={copy}
                onDiscard={() => setConfirmDiscard(true)}
              />
            )
          )}
        </section>
      )}

      {data.action_items.length > 0 && (
        <section aria-labelledby="prep-actions" className="space-y-2">
          <h2 id="prep-actions" className={heading}>
            Open action items
          </h2>
          <ul className="space-y-1.5">
            {data.action_items.map((a) => (
              <ActionRow key={a.note_id} item={a} />
            ))}
          </ul>
        </section>
      )}
      <NoteList id="prep-decisions" title="Decisions" notes={data.decisions} />
      <NoteList id="prep-questions" title="Open questions" notes={data.open_questions} />

      <ConfirmDialog
        open={confirmDiscard}
        title="Discard the brief?"
        confirmLabel="Discard brief"
        danger
        onConfirm={() => void discard()}
        onCancel={() => setConfirmDiscard(false)}
      >
        The written brief is deleted. The lists stay, and you can write a new brief at any time.
      </ConfirmDialog>
    </div>
  )
}

function Brief({
  brief,
  stale,
  titles,
  copy,
  onDiscard,
}: {
  brief: PrepBrief
  stale: boolean
  titles: Map<string, string>
  copy: (text: string) => Promise<void>
  onDiscard: () => void
}) {
  const [notice, setNotice] = useState<string | null>(null)

  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(null), 2500)
    return () => clearTimeout(timer)
  }, [notice])

  const onCopy = async () => {
    try {
      await copy(brief.agenda.map((a) => `- ${a}`).join('\n'))
      setNotice('Copied')
    } catch {
      setNotice("Couldn't copy")
    }
  }

  return (
    <div className="space-y-3">
      {stale && (
        <p role="status" className="rounded-md bg-warning/10 p-2 text-sm">
          The earlier meetings changed since this brief was written. Rewrite it to include them.
        </p>
      )}
      {brief.points.length === 0 ? (
        <p className="text-sm text-muted">Nothing to pick up.</p>
      ) : (
        <ul aria-label="Brief" className="list-disc space-y-1.5 pl-5 text-sm">
          {brief.points.map((p, i) => (
            <li key={i}>
              {p.text}{' '}
              <span className="text-xs text-muted">
                (
                {p.meeting_ids.map((id, j) => (
                  <span key={id}>
                    {j > 0 && ', '}
                    <Link to={`/meetings/${id}`} className="hover:underline">
                      {titles.get(id) ?? 'meeting'}
                    </Link>
                  </span>
                ))}
                )
              </span>
            </li>
          ))}
        </ul>
      )}
      {brief.removed > 0 && (
        <p className="text-xs text-muted">
          {brief.removed === 1
            ? '1 point was removed: it cited something the earlier meetings don’t contain.'
            : `${brief.removed} points were removed: they cited things the earlier meetings don’t contain.`}
        </p>
      )}
      {brief.agenda.length > 0 && (
        <div className="space-y-1">
          <h3 className="text-xs font-medium text-muted">Suggested agenda</h3>
          <ol aria-label="Suggested agenda" className="list-decimal space-y-0.5 pl-5 text-sm">
            {brief.agenda.map((a, i) => (
              <li key={i}>{a}</li>
            ))}
          </ol>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {brief.agenda.length > 0 && (
          <button type="button" onClick={() => void onCopy()} className={button}>
            <Copy aria-hidden className="size-4" /> Copy agenda
          </button>
        )}
        <button
          type="button"
          onClick={onDiscard}
          className={`${button} ml-auto hover:text-recording`}
        >
          <Trash2 aria-hidden className="size-4" /> Discard
        </button>
        {notice && (
          <span role="status" className="text-xs text-muted">
            {notice}
          </span>
        )}
      </div>
    </div>
  )
}

function ActionRow({ item }: { item: PrepActionItem }) {
  const due = item.due_date ? formatDay(item.due_date) : item.due_text
  return (
    <li className="text-sm">
      <span>{item.text}</span>
      <span className="ml-2 text-xs text-muted">
        {item.owner ?? 'No owner'}
        {due && ` · due ${due}`}
        {item.due_group === 'overdue' && (
          <span className="ml-1 font-medium text-recording">Overdue</span>
        )}
        {' · '}
        <Link to={`/meetings/${item.meeting_id}`} className="hover:underline">
          {item.meeting_title}
        </Link>
      </span>
    </li>
  )
}

function NoteList({ id, title, notes }: { id: string; title: string; notes: PrepNote[] }) {
  if (notes.length === 0) return null
  return (
    <section aria-labelledby={id} className="space-y-2">
      <h2 id={id} className="text-sm font-semibold">
        {title}
      </h2>
      <ul className="space-y-1.5">
        {notes.map((n) => (
          <li key={n.note_id} className="text-sm">
            {n.text}{' '}
            <Link to={`/meetings/${n.meeting_id}`} className="text-xs text-muted hover:underline">
              {n.meeting_title}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}
