import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, X } from 'lucide-react'
import { useState } from 'react'

import { ConfirmDialog } from './ConfirmDialog'

import { getSpeakers, mergeSpeakers, setSpeaker, updateParticipants } from '../lib/meetings'
import type { MeetingDetail, Participant, ParticipantEdit, Speaker } from '../lib/types'

const field = 'min-w-0 rounded-md border border-border bg-surface px-2 py-1 text-sm'
const SOURCE_LABEL = { mic: 'Your microphone', system: 'Call audio' } as const

interface Props {
  meeting: MeetingDetail
  /** Called after participants or speaker matches change (transcript names). */
  onChanged?: () => void
}

/** Participants of a meeting and which of them each speaker label is. */
export function PeoplePanel({ meeting, onChanged }: Props) {
  return (
    <div className="h-full space-y-6 overflow-y-auto px-4 py-3">
      <ParticipantsEditor meeting={meeting} onChanged={onChanged} />
      <SpeakerMatches meeting={meeting} onChanged={onChanged} />
    </div>
  )
}

function toEdit(p: Participant): ParticipantEdit {
  return { id: p.id, display_name: p.display_name, email: p.email, role: p.role }
}

function ParticipantsEditor({ meeting, onChanged }: Props) {
  const client = useQueryClient()
  const [rows, setRows] = useState<ParticipantEdit[]>(() => meeting.participants.map(toEdit))
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState<{ tone: 'ok' | 'error'; text: string } | null>(null)

  const original = JSON.stringify(meeting.participants.map(toEdit))
  const dirty = JSON.stringify(rows) !== original
  const blank = rows.some((r) => !r.display_name.trim())

  const change = (index: number, patch: Partial<ParticipantEdit>) =>
    setRows((all) => all.map((r, i) => (i === index ? { ...r, ...patch } : r)))

  const save = async () => {
    setSaving(true)
    setMessage(null)
    try {
      const body = rows.map((r) => ({
        ...r,
        display_name: r.display_name.trim(),
        email: r.email?.trim() || null,
        role: r.role?.trim() || null,
      }))
      const detail = await updateParticipants(meeting.id, body)
      client.setQueryData(['meeting', meeting.id], detail)
      setRows(detail.participants.map(toEdit))
      await client.invalidateQueries({ queryKey: ['speakers', meeting.id] })
      onChanged?.()
      setMessage({ tone: 'ok', text: 'Saved' })
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <section aria-labelledby="participants-title">
      <h2 id="participants-title" className="text-sm font-semibold">
        Participants
      </h2>
      {rows.length === 0 && <p className="mt-1 text-sm text-muted">No participants yet.</p>}
      <ul className="mt-2 space-y-1.5">
        {rows.map((r, i) => (
          <li key={r.id ?? `new-${i}`} className="flex items-center gap-1.5">
            <input
              aria-label={`Name ${i + 1}`}
              className={`${field} flex-[2]`}
              value={r.display_name}
              maxLength={120}
              placeholder="Name"
              onChange={(e) => change(i, { display_name: e.target.value })}
            />
            <input
              aria-label={`Role ${i + 1}`}
              className={`${field} flex-1`}
              value={r.role ?? ''}
              maxLength={200}
              placeholder="Role"
              onChange={(e) => change(i, { role: e.target.value })}
            />
            <input
              aria-label={`Email ${i + 1}`}
              className={`${field} flex-[1.5]`}
              value={r.email ?? ''}
              maxLength={200}
              placeholder="Email"
              onChange={(e) => change(i, { email: e.target.value })}
            />
            <button
              type="button"
              aria-label={`Remove ${r.display_name || 'participant'}`}
              onClick={() => setRows((all) => all.filter((_, j) => j !== i))}
              className="rounded p-1 text-muted hover:text-recording"
            >
              <X aria-hidden className="size-4" />
            </button>
          </li>
        ))}
      </ul>
      <div className="mt-2 flex items-center gap-3">
        <button
          type="button"
          onClick={() => setRows((all) => [...all, { display_name: '' }])}
          className="inline-flex items-center gap-1 text-sm text-accent"
        >
          <Plus aria-hidden className="size-4" /> Add participant
        </button>
        <button
          type="button"
          disabled={!dirty || blank || saving}
          onClick={() => void save()}
          className="ml-auto rounded-md bg-accent px-3 py-1 text-sm font-medium text-on-accent disabled:opacity-40"
        >
          Save participants
        </button>
        {message && (
          <span
            role={message.tone === 'error' ? 'alert' : 'status'}
            className={`text-xs ${message.tone === 'error' ? 'text-recording' : 'text-muted'}`}
          >
            {message.text}
          </span>
        )}
      </div>
    </section>
  )
}

function SpeakerMatches({ meeting, onChanged }: Props) {
  const client = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [merge, setMerge] = useState<{ from: Speaker; into: string } | null>(null)
  const [merging, setMerging] = useState(false)
  const speakers = useQuery({
    queryKey: ['speakers', meeting.id],
    queryFn: () => getSpeakers(meeting.id),
  })

  const choose = async (speaker: Speaker, value: string) => {
    setError(null)
    try {
      const updated = await setSpeaker(meeting.id, {
        source: speaker.source,
        speaker_label: speaker.speaker_label,
        participant_id: value ? Number(value) : null,
      })
      client.setQueryData(['speakers', meeting.id], updated)
      onChanged?.()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const confirmMerge = async () => {
    if (!merge) return
    setMerging(true)
    setError(null)
    try {
      const updated = await mergeSpeakers(meeting.id, {
        source: merge.from.source,
        from_label: merge.from.speaker_label,
        into_label: merge.into,
      })
      client.setQueryData(['speakers', meeting.id], updated)
      onChanged?.()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setMerging(false)
      setMerge(null)
    }
  }

  return (
    <section aria-labelledby="speakers-title">
      <h2 id="speakers-title" className="text-sm font-semibold">
        Speakers
      </h2>
      <p className="mt-0.5 text-xs text-muted">
        Stenivo labels speech by where it came from and, in person, by voice. Say who each label is
        and the transcript and exports use their name. If one person got two labels, mark them as
        the same person.
      </p>
      {speakers.data?.length === 0 && (
        <p className="mt-2 text-sm text-muted">No one has spoken yet.</p>
      )}
      <ul className="mt-2 space-y-1.5">
        {speakers.data?.map((s) => (
          <li key={`${s.source}:${s.speaker_label}`} className="flex items-center gap-3 text-sm">
            <span className="w-40 shrink-0">
              <span className="font-medium">{s.speaker_label}</span>
              <span className="block text-xs text-muted">
                {SOURCE_LABEL[s.source] ?? s.source} · {s.segments}{' '}
                {s.segments === 1 ? 'line' : 'lines'}
              </span>
            </span>
            <select
              aria-label={`Who is ${s.speaker_label}?`}
              className={field}
              value={s.participant_id ?? ''}
              disabled={meeting.participants.length === 0}
              onChange={(e) => void choose(s, e.target.value)}
            >
              <option value="">
                {meeting.participants.length ? 'Not set' : 'Add participants first'}
              </option>
              {meeting.participants.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.display_name}
                </option>
              ))}
            </select>
            <SameAs
              speaker={s}
              all={speakers.data}
              onPick={(into) => setMerge({ from: s, into })}
            />
          </li>
        ))}
      </ul>
      <ConfirmDialog
        open={merge !== null}
        title="Same person?"
        confirmLabel="Merge"
        busy={merging}
        onConfirm={() => void confirmMerge()}
        onCancel={() => setMerge(null)}
      >
        {merge && (
          <p>
            Every line labelled <strong>{merge.from.speaker_label}</strong> becomes{' '}
            <strong>{merge.into}</strong>. This can&apos;t be undone.
          </p>
        )}
      </ConfirmDialog>
      {(error || speakers.isError) && (
        <p role="alert" className="mt-2 text-xs text-recording">
          {error ?? speakers.error?.message}
        </p>
      )}
    </section>
  )
}

/** "Same person as…": offered when another label came from the same source. */
function SameAs({
  speaker,
  all,
  onPick,
}: {
  speaker: Speaker
  all: Speaker[]
  onPick: (into: string) => void
}) {
  const others = all.filter(
    (o) => o.source === speaker.source && o.speaker_label !== speaker.speaker_label,
  )
  if (others.length === 0) return null
  return (
    <select
      aria-label={`${speaker.speaker_label} is the same person as`}
      className={`${field} text-muted`}
      value=""
      onChange={(e) => e.target.value && onPick(e.target.value)}
    >
      <option value="">Same person as…</option>
      {others.map((o) => (
        <option key={o.speaker_label} value={o.speaker_label}>
          {o.speaker_label}
        </option>
      ))}
    </select>
  )
}
