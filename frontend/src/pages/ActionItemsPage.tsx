import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { Pencil, Search } from 'lucide-react'
import { type FormEvent, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import {
  DUE_GROUPS,
  formatDay,
  getActionItemOwners,
  listActionItems,
  setActionStatus,
} from '../lib/actionItems'
import { formatDateTime, meetingPath } from '../lib/format'
import { patchNote } from '../lib/meetings'
import {
  type ActionItem,
  type ActionItemQuery,
  type ActionStatusFilter,
  type DueGroup,
  MEETING_TYPES,
  type MeetingType,
} from '../lib/types'

const PAGE_SIZE = 100
const NO_OWNER = '__none__'
const field = 'rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm'

const STATUSES: [ActionStatusFilter, string][] = [
  ['open', 'Open'],
  ['done', 'Done'],
  ['cancelled', 'Cancelled'],
  ['all', 'Any status'],
]

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms)
    return () => clearTimeout(timer)
  }, [value, ms])
  return debounced
}

function meetingLink(item: { meeting: ActionItem['meeting'] }, segment?: number): string {
  const path = meetingPath(item.meeting.id, item.meeting.status)
  return segment === undefined ? path : `${path}?segment=${segment}`
}

/** Every action item across meetings, with owner, due date and status (M14). */
export function ActionItemsPage() {
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [text, setText] = useState(params.get('q') ?? '')
  const q = useDebounced(text.trim(), 250)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState<number | null>(null)

  const status = (params.get('status') ?? 'open') as ActionStatusFilter
  const owner = params.get('owner') ?? ''
  const type = params.get('type') ?? ''
  const from = params.get('from') ?? ''
  const to = params.get('to') ?? ''
  const due = (params.get('due') ?? '') as DueGroup | ''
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

  const query: ActionItemQuery = {
    status,
    owner: owner && owner !== NO_OWNER ? owner : undefined,
    no_owner: owner === NO_OWNER || undefined,
    meeting_type: (type || undefined) as MeetingType | undefined,
    date_from: from || undefined,
    date_to: to || undefined,
    due: due || undefined,
    q: q || undefined,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  }
  const items = useQuery({
    queryKey: ['action-items', query],
    queryFn: () => listActionItems(query),
    placeholderData: keepPreviousData,
  })
  const owners = useQuery({ queryKey: ['action-items', 'owners'], queryFn: getActionItemOwners })

  const refresh = () => client.invalidateQueries({ queryKey: ['action-items'] })

  const tick = async (item: ActionItem, done: boolean) => {
    setError(null)
    try {
      await setActionStatus(item, done ? 'done' : 'open')
    } catch (e) {
      setError((e as Error).message)
    }
    await refresh()
  }

  const data = items.data
  const filtered = Boolean(q || owner || type || from || to || due || status !== 'open')
  const pages = data ? Math.ceil(data.total / PAGE_SIZE) : 0
  const grouped = status === 'open' && !due

  const row = (item: ActionItem) => (
    <ActionItemRow
      key={item.id}
      item={item}
      editing={editing === item.id}
      onEdit={() => setEditing(editing === item.id ? null : item.id)}
      onTick={(done) => void tick(item, done)}
      onSaved={() => {
        setEditing(null)
        void refresh()
      }}
    />
  )

  return (
    <section className="mx-auto max-w-4xl">
      <h1 className="text-xl font-semibold tracking-tight">Action items</h1>
      <p className="mt-1 text-sm text-muted">
        Every action item from your meetings. Ticking one here ticks it on its meeting too.
      </p>

      <div className="mt-4 flex flex-wrap items-end gap-2">
        <label className="relative min-w-56 flex-1">
          <span className="sr-only">Search action items</span>
          <Search aria-hidden className="absolute top-2.5 left-2.5 size-4 text-muted" />
          <input
            type="search"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder="Search action items"
            maxLength={200}
            className={`${field} w-full pl-8`}
          />
        </label>
        <select
          aria-label="Status"
          className={field}
          value={status}
          onChange={(e) => update({ status: e.target.value === 'open' ? '' : e.target.value })}
        >
          {STATUSES.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <select
          aria-label="Owner"
          className={field}
          value={owner}
          onChange={(e) => update({ owner: e.target.value })}
        >
          <option value="">Anyone</option>
          <option value={NO_OWNER}>No owner</option>
          {(owners.data ?? []).map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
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
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted">
        <label className="flex items-center gap-1.5">
          Meetings from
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
      </div>

      {data && (
        <div role="group" aria-label="Due" className="mt-3 flex flex-wrap gap-1.5">
          {DUE_GROUPS.map(([group, label]) => (
            <button
              key={group}
              type="button"
              aria-pressed={due === group}
              onClick={() => update({ due: due === group ? '' : group })}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${
                due === group
                  ? 'border-accent bg-accent-soft text-accent'
                  : 'border-border text-muted hover:text-text'
              } ${group === 'overdue' && data.counts.overdue ? 'font-medium' : ''}`}
            >
              {label} · {data.counts[group]}
            </button>
          ))}
          <span className="ml-auto text-sm text-muted" role="status">
            {data.total} {data.total === 1 ? 'item' : 'items'}
          </span>
        </div>
      )}

      {(error || items.isError) && (
        <p role="alert" className="mt-3 text-sm text-recording">
          {error ?? (items.error as Error).message}
        </p>
      )}

      {data && data.total === 0 && (
        <p className="mt-10 text-center text-sm text-muted">
          {filtered
            ? 'No action items match these filters.'
            : 'No open action items. When a meeting assigns a task, it shows up here.'}
        </p>
      )}

      {data &&
        (grouped ? (
          DUE_GROUPS.map(([group, label]) => {
            const inGroup = data.items.filter((i) => i.due_group === group)
            if (!inGroup.length) return null
            return (
              <section key={group} aria-label={label} className="mt-5">
                <h2
                  className={`text-sm font-medium ${group === 'overdue' ? 'text-recording' : 'text-muted'}`}
                >
                  {label}
                </h2>
                <ul className="mt-1.5 divide-y divide-border rounded-lg border border-border bg-surface">
                  {inGroup.map(row)}
                </ul>
              </section>
            )
          })
        ) : (
          <ul className="mt-4 divide-y divide-border rounded-lg border border-border bg-surface empty:hidden">
            {data.items.map(row)}
          </ul>
        ))}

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
    </section>
  )
}

function ActionItemRow({
  item,
  editing,
  onEdit,
  onTick,
  onSaved,
}: {
  item: ActionItem
  editing: boolean
  onEdit: () => void
  onTick: (done: boolean) => void
  onSaved: () => void
}) {
  const done = item.status === 'done'
  const repeats = item.repeats.length
  return (
    <li className="px-4 py-3">
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          className="mt-1 size-4 accent-accent"
          checked={done}
          disabled={item.status === 'cancelled'}
          aria-label={done ? `Reopen "${item.text}"` : `Mark "${item.text}" done`}
          onChange={(e) => onTick(e.target.checked)}
        />
        <div className="min-w-0 flex-1">
          <p
            className={`text-sm ${done || item.status === 'cancelled' ? 'text-muted line-through' : ''}`}
          >
            {item.text}
          </p>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-muted">
            {item.owner && <span className="rounded bg-accent-soft px-1.5">{item.owner}</span>}
            {item.due_date ? (
              <span
                className={`rounded px-1.5 ${
                  item.due_group === 'overdue' && item.status === 'open'
                    ? 'bg-recording/10 text-recording'
                    : 'bg-accent-soft'
                }`}
                title={item.due_text ? `Said: “${item.due_text}”` : undefined}
              >
                Due {formatDay(item.due_date)}
              </span>
            ) : (
              item.due_text && (
                <span className="rounded bg-accent-soft px-1.5">{item.due_text}</span>
              )
            )}
            <Link
              to={meetingLink(item, item.evidence[0])}
              className="hover:text-accent hover:underline"
            >
              {item.meeting.title}
            </Link>
            <span>{formatDateTime(item.meeting.date)}</span>
            {item.status === 'cancelled' && <span>Cancelled</span>}
          </div>
          {repeats > 0 && (
            <details className="mt-1 text-xs text-muted">
              <summary className="cursor-pointer hover:text-text">
                Also in {repeats} {repeats === 1 ? 'meeting' : 'meetings'}
              </summary>
              <ul className="mt-1 ml-4 list-disc">
                {item.repeats.map((r) => (
                  <li key={r.note_id}>
                    <Link to={meetingLink(r)} className="hover:text-accent hover:underline">
                      {r.meeting.title}
                    </Link>{' '}
                    · {formatDateTime(r.meeting.date)}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
        <button
          type="button"
          aria-label={`Edit "${item.text}"`}
          aria-expanded={editing}
          onClick={onEdit}
          className="rounded p-1.5 text-muted hover:bg-bg hover:text-text"
        >
          <Pencil aria-hidden className="size-4" />
        </button>
      </div>
      {editing && <ActionItemEditor item={item} onSaved={onSaved} onCancel={onEdit} />}
    </li>
  )
}

function ActionItemEditor({
  item,
  onSaved,
  onCancel,
}: {
  item: ActionItem
  onSaved: () => void
  onCancel: () => void
}) {
  const [text, setText] = useState(item.text)
  const [owner, setOwner] = useState(item.owner ?? '')
  const [dueDate, setDueDate] = useState(item.due_date ?? '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!text.trim()) {
      setError('The action item needs some text.')
      return
    }
    setSaving(true)
    setError(null)
    try {
      await patchNote(item.meeting.id, item.id, {
        text: text.trim(),
        owner: owner.trim(),
        due_date: dueDate || null,
      })
      onSaved()
    } catch (e) {
      setError((e as Error).message)
      setSaving(false)
    }
  }

  return (
    <form
      aria-label="Edit action item"
      onSubmit={(e) => void save(e)}
      className="mt-2 ml-7 grid gap-2 rounded-md border border-border bg-bg p-3 text-sm sm:grid-cols-[1fr_12rem_10rem]"
    >
      <label className="flex flex-col gap-1">
        <span className="text-xs text-muted">Action item</span>
        <input
          className={field}
          value={text}
          maxLength={1000}
          onChange={(e) => setText(e.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className="text-xs text-muted">Owner</span>
        <input
          className={field}
          value={owner}
          maxLength={200}
          onChange={(e) => setOwner(e.target.value)}
        />
      </label>
      <label className="flex flex-col gap-1">
        <span className="text-xs text-muted">Due date</span>
        <input
          type="date"
          className={field}
          value={dueDate}
          onChange={(e) => setDueDate(e.target.value)}
        />
      </label>
      {item.due_text && (
        <p className="text-xs text-muted sm:col-span-3">Said in the meeting: “{item.due_text}”</p>
      )}
      {error && (
        <p role="alert" className="text-xs text-recording sm:col-span-3">
          {error}
        </p>
      )}
      <div className="flex gap-2 sm:col-span-3">
        <button
          type="submit"
          disabled={saving}
          className="rounded-md bg-accent px-3 py-1 text-sm font-medium text-on-accent disabled:opacity-50"
        >
          Save
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded-md border border-border px-3 py-1 text-sm"
        >
          Cancel
        </button>
      </div>
      <p className="text-xs text-muted sm:col-span-3">
        Your edit is kept: the AI won't change this item again.
      </p>
    </form>
  )
}
