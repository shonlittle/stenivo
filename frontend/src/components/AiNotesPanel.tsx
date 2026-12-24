import { AlertTriangle, Loader2, RefreshCw, Sparkles, Trash2 } from 'lucide-react'
import { useState } from 'react'

import { formatDay } from '../lib/actionItems'
import { formatClock } from '../lib/live'
import { GENERAL_SECTIONS } from '../lib/templates'
import type {
  NoteItem,
  NoteKind,
  NotePatch,
  NotesStatus,
  NotesView,
  TemplateSection,
} from '../lib/types'

const MAX_CHIPS = 4

interface Props {
  /** The meeting template's sections, in order; General until it loads. */
  sections?: TemplateSection[]
  notes: NotesView | null
  status: NotesStatus | null
  live: boolean
  /** Being imported (M24): notes come once, at the end. */
  importing?: boolean
  segmentStart: (segmentId: number) => number | undefined
  onJump: (segmentId: number) => void
  onRefresh: () => void
  onPatch: (noteId: number, patch: NotePatch) => Promise<void>
  onDelete: (noteId: number) => Promise<void>
}

/** AI notes by section; every item links to the transcript lines it came from. */
export function AiNotesPanel({
  sections = GENERAL_SECTIONS,
  notes,
  status,
  live,
  importing = false,
  segmentStart,
  onJump,
  onRefresh,
  onPatch,
  onDelete,
}: Props) {
  const state = status?.state ?? 'idle'
  const items = notes?.items ?? []
  const running = state === 'running'
  const final = notes?.final_summary ?? null

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 px-4 pt-3 pb-2 text-xs text-muted">
        <Sparkles aria-hidden className="size-3.5" />
        <span aria-live="polite">{final ? 'Final notes' : statusLine(status)}</span>
        {!final && !importing && (
          <button
            type="button"
            onClick={onRefresh}
            disabled={running}
            className="ml-auto inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-text disabled:opacity-50"
          >
            {running ? (
              <Loader2 aria-hidden className="size-3.5 animate-spin" />
            ) : (
              <RefreshCw aria-hidden className="size-3.5" />
            )}
            Refresh notes
          </button>
        )}
      </div>

      {(state === 'error' || state === 'disabled') && status?.message && (
        <div
          role="status"
          className="mx-4 mb-2 flex items-start gap-2 rounded-md border border-warning/40 bg-warning/10 px-3 py-1.5 text-sm"
        >
          <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0" />
          <span>
            {status.message}
            {state === 'error' && ' Recording and transcription continue.'}
          </span>
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-4" aria-label="AI notes">
        {final ? (
          <section className="mb-4" aria-label="Summary">
            <h3 className="mb-1 text-xs font-semibold tracking-wide text-muted uppercase">
              Summary
            </h3>
            {final.text.split(/\n{2,}/).map((paragraph, index) => (
              // oxlint-disable-next-line react/no-array-index-key -- static paragraphs
              <p key={index} className="mb-2 text-sm leading-relaxed">
                {paragraph}
              </p>
            ))}
          </section>
        ) : (
          notes?.rolling_summary && (
            <section className="mb-4">
              <h3 className="mb-1 text-xs font-semibold tracking-wide text-muted uppercase">
                Summary so far
              </h3>
              <p className="text-sm leading-relaxed">{notes.rolling_summary}</p>
            </section>
          )
        )}
        {items.length === 0 && (
          <p className="mt-8 text-center text-sm text-muted">
            {live
              ? 'Notes appear after a few minutes of conversation.'
              : importing
                ? 'Notes are written once the whole recording is transcribed.'
                : 'No AI notes for this meeting.'}
          </p>
        )}
        {headings(sections).map(([kind, title]) => {
          const inSection = items.filter((i) => i.kind === kind)
          if (inSection.length === 0) return null
          if (kind === 'open_question') {
            // Unresolved questions first: they are what the meeting left open.
            inSection.sort((a, b) => Number(a.resolution !== null) - Number(b.resolution !== null))
          }
          const unresolved = inSection.filter((i) => i.resolution === null).length
          return (
            <section key={kind} className="mb-4">
              <h3 className="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">
                {title}
                {kind === 'open_question' && unresolved > 0 && (
                  <span className="ml-1.5 font-normal normal-case">· {unresolved} unresolved</span>
                )}
              </h3>
              <ul className="space-y-1.5">
                {inSection.map((item) => (
                  <NoteRow
                    key={item.id}
                    item={item}
                    segmentStart={segmentStart}
                    onJump={onJump}
                    onPatch={onPatch}
                    onDelete={onDelete}
                  />
                ))}
              </ul>
            </section>
          )
        })}
      </div>

      {notes && notes.usage.calls > 0 && (
        <p className="border-t border-border px-4 py-1.5 text-xs text-muted" title="Token use">
          {notes.usage.calls} AI {notes.usage.calls === 1 ? 'call' : 'calls'} ·{' '}
          {fmt(notes.usage.input_tokens)} in / {fmt(notes.usage.output_tokens)} out tokens
          {notes.usage.cache_read_tokens > 0 && ` · ${fmt(notes.usage.cache_read_tokens)} cached`}
          {notes.usage.failed_calls > 0 && ` · ${notes.usage.failed_calls} failed`}
        </p>
      )}
    </div>
  )
}

function NoteRow({
  item,
  segmentStart,
  onJump,
  onPatch,
  onDelete,
}: {
  item: NoteItem
  segmentStart: Props['segmentStart']
  onJump: Props['onJump']
  onPatch: Props['onPatch']
  onDelete: Props['onDelete']
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(item.text)
  const [error, setError] = useState<string | null>(null)
  const isAction = item.kind === 'action_item'
  const done = item.status === 'done'

  const save = async (patch: NotePatch) => {
    setError(null)
    try {
      await onPatch(item.id, patch)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const commit = () => {
    setEditing(false)
    const text = draft.trim()
    if (text && text !== item.text) void save({ text })
    else setDraft(item.text)
  }

  const chips = item.evidence.slice(0, MAX_CHIPS)
  return (
    <li className="group rounded-md px-1.5 py-1 text-sm hover:bg-bg" data-testid="note">
      <div className="flex items-start gap-2">
        {isAction && (
          <input
            type="checkbox"
            aria-label={`Mark "${item.text}" ${done ? 'open' : 'done'}`}
            checked={done}
            onChange={() => void save({ status: done ? 'open' : 'done' })}
            className="mt-1"
          />
        )}
        <div className="min-w-0 flex-1">
          {editing ? (
            <input
              aria-label="Edit note"
              value={draft}
              maxLength={1000}
              // oxlint-disable-next-line jsx-a11y/no-autofocus -- entering edit mode on click
              autoFocus
              onChange={(e) => setDraft(e.target.value)}
              onBlur={commit}
              onKeyDown={(e) => {
                if (e.key === 'Enter') e.currentTarget.blur()
                if (e.key === 'Escape') {
                  setDraft(item.text)
                  setEditing(false)
                }
              }}
              className="w-full rounded border border-border bg-surface px-1.5 py-0.5"
            />
          ) : (
            <button
              type="button"
              title="Edit"
              onClick={() => {
                setDraft(item.text)
                setEditing(true)
              }}
              className={`text-left leading-snug ${done ? 'text-muted line-through' : ''}`}
            >
              {item.text}
            </button>
          )}
          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
            {item.owner && <span className="rounded bg-accent-soft px-1.5">{item.owner}</span>}
            {item.due_text && (
              <span className="rounded bg-accent-soft px-1.5">{item.due_text}</span>
            )}
            {item.due_date && (
              <span className="rounded bg-accent-soft px-1.5">Due {formatDay(item.due_date)}</span>
            )}
            {item.resolution && <span>Answered: {item.resolution}</span>}
            {chips.map((segmentId) => {
              const start = segmentStart(segmentId)
              const label = start === undefined ? `#${segmentId}` : formatClock(start)
              return (
                <button
                  key={segmentId}
                  type="button"
                  onClick={() => onJump(segmentId)}
                  aria-label={`Show source at ${label}`}
                  className="rounded border border-border px-1 font-mono tabular-nums hover:border-accent hover:text-accent"
                >
                  {label}
                </button>
              )
            })}
            {item.evidence.length > MAX_CHIPS && <span>+{item.evidence.length - MAX_CHIPS}</span>}
            {item.origin === 'user' ? <span>· yours</span> : item.locked && <span>· edited</span>}
          </div>
          {error && (
            <p role="alert" className="text-xs text-recording">
              {error}
            </p>
          )}
        </div>
        <button
          type="button"
          aria-label={`Delete note "${item.text}"`}
          onClick={() => void onDelete(item.id).catch((e: Error) => setError(e.message))}
          className="text-muted opacity-0 group-hover:opacity-100 focus:opacity-100"
        >
          <Trash2 aria-hidden className="size-3.5" />
        </button>
      </div>
    </li>
  )
}

/**
 * The template's headings in its order, then any other kind that has items
 * (e.g. notes you added yourself) so nothing is ever hidden.
 */
function headings(sections: TemplateSection[]): [NoteKind, string][] {
  const listed = new Set(sections.map((s) => s.kind))
  return [
    ...sections.map((s): [NoteKind, string] => [s.kind, s.title]),
    ...GENERAL_SECTIONS.filter((s) => !listed.has(s.kind)).map((s): [NoteKind, string] => [
      s.kind,
      s.title,
    ]),
  ]
}

function fmt(n: number): string {
  return n >= 10_000 ? `${Math.round(n / 1000)}k` : n.toLocaleString()
}

function statusLine(status: NotesStatus | null): string {
  switch (status?.state) {
    case 'running':
      return 'Updating notes…'
    case 'disabled':
      return 'AI notes are off'
    case 'error':
      return 'AI notes paused; retrying'
    default:
      if (!status?.last_run_at) return 'AI notes'
      return `Updated ${new Date(status.last_run_at).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
      })}`
  }
}
