import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Copy, Loader2, Mail, RefreshCw, Trash2 } from 'lucide-react'
import { type FormEvent, useEffect, useState } from 'react'

import {
  discardFollowup,
  getFollowup,
  mailtoLink,
  saveFollowup,
  writeFollowup,
} from '../lib/followup'
import type { FollowupDraft } from '../lib/types'
import { ConfirmDialog } from './ConfirmDialog'

const field =
  'w-full rounded-md border border-border bg-bg px-2.5 py-1.5 text-sm outline-none focus:border-accent'
const button =
  'inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-accent-soft disabled:opacity-40'

interface Props {
  meetingId: string
  /** Injected in tests; defaults to the clipboard. */
  copy?: (text: string) => Promise<void>
}

/** Write, edit and copy the follow-up email for a finished meeting (M15). Never sends. */
export function FollowupPanel({
  meetingId,
  copy = (t) => navigator.clipboard.writeText(t),
}: Props) {
  const client = useQueryClient()
  const key = ['followup', meetingId]
  const state = useQuery({ queryKey: key, queryFn: () => getFollowup(meetingId) })
  const [instruction, setInstruction] = useState('')
  const [writing, setWriting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<'replace' | 'discard' | null>(null)

  const draft = state.data?.draft ?? null

  const write = async (replace = false) => {
    if (draft?.edited && !replace) {
      setConfirm('replace') // D36: never overwrite the user's edit without asking
      return
    }
    setWriting(true)
    setError(null)
    try {
      const written = await writeFollowup(meetingId, instruction, replace)
      client.setQueryData(key, { ...state.data, draft: written, busy: false })
    } catch (e) {
      setError((e as Error).message)
      await client.invalidateQueries({ queryKey: key })
    } finally {
      setWriting(false)
    }
  }

  const discard = async () => {
    setConfirm(null)
    setError(null)
    try {
      await discardFollowup(meetingId)
      await client.invalidateQueries({ queryKey: key })
    } catch (e) {
      setError((e as Error).message)
    }
  }

  if (state.isPending) {
    return <p className="p-4 text-sm text-muted">Loading…</p>
  }
  if (state.isError) {
    return (
      <p role="alert" className="p-4 text-sm text-recording">
        {state.error.message}
      </p>
    )
  }
  const { ready, reason, recipients } = state.data

  const instructionBox = (
    <label className="flex-1">
      <span className="sr-only">Instruction (optional)</span>
      <input
        className={field}
        value={instruction}
        maxLength={300}
        placeholder="Optional: who it's for, tone or length — e.g. “for the client, more formal”"
        onChange={(e) => setInstruction(e.target.value)}
      />
    </label>
  )

  return (
    <div className="h-full overflow-y-auto px-4 py-3">
      <p className="text-sm text-muted">
        A follow-up email written from this meeting's summary and notes. Stenivo never sends it:
        check it, then copy it or open it in your mail app.
      </p>

      {!ready && <p className="mt-4 text-sm text-muted">{reason}</p>}

      {error && (
        <p role="alert" className="mt-3 text-sm text-recording">
          {error}
        </p>
      )}

      {ready && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {instructionBox}
          <button
            type="button"
            disabled={writing || state.data.busy}
            onClick={() => void write()}
            className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-on-accent disabled:opacity-40"
          >
            {draft ? (
              <RefreshCw aria-hidden className="size-4" />
            ) : (
              <Mail aria-hidden className="size-4" />
            )}
            {draft ? 'Rewrite' : 'Write follow-up'}
          </button>
        </div>
      )}

      {writing && (
        <p role="status" className="mt-4 flex items-center gap-2 text-sm text-muted">
          <Loader2 aria-hidden className="size-4 animate-spin" /> Writing the follow-up…
        </p>
      )}

      {draft && !writing && (
        <DraftEditor
          key={draft.updated_at}
          meetingId={meetingId}
          draft={draft}
          recipients={recipients}
          copy={copy}
          onSaved={(saved) => client.setQueryData(key, { ...state.data, draft: saved })}
          onDiscard={() => setConfirm('discard')}
        />
      )}

      <ConfirmDialog
        open={confirm === 'replace'}
        title="Replace your edited draft?"
        confirmLabel="Replace draft"
        danger
        onConfirm={() => {
          setConfirm(null)
          void write(true)
        }}
        onCancel={() => setConfirm(null)}
      >
        You changed this draft. Writing a new one replaces your changes.
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === 'discard'}
        title="Discard the follow-up draft?"
        confirmLabel="Discard draft"
        danger
        onConfirm={() => void discard()}
        onCancel={() => setConfirm(null)}
      >
        The draft is deleted. You can write a new one at any time.
      </ConfirmDialog>
    </div>
  )
}

function DraftEditor({
  meetingId,
  draft,
  recipients,
  copy,
  onSaved,
  onDiscard,
}: {
  meetingId: string
  draft: FollowupDraft
  recipients: string[]
  copy: (text: string) => Promise<void>
  onSaved: (draft: FollowupDraft) => void
  onDiscard: () => void
}) {
  const [subject, setSubject] = useState(draft.subject)
  const [body, setBody] = useState(draft.body)
  const [saving, setSaving] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const dirty = subject !== draft.subject || body !== draft.body

  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(null), 2500)
    return () => clearTimeout(timer)
  }, [notice])

  const save = async (event?: FormEvent) => {
    event?.preventDefault()
    if (!subject.trim() || !body.trim()) {
      setError('The subject and the message both need some text.')
      return
    }
    setSaving(true)
    setError(null)
    try {
      onSaved(await saveFollowup(meetingId, subject.trim(), body))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  const onCopy = async () => {
    try {
      await copy(`Subject: ${subject}\n\n${body}`)
      setNotice('Copied')
    } catch {
      setError("Couldn't copy. Select the text and copy it instead.")
    }
  }

  const mailto = mailtoLink(recipients, subject, body)

  return (
    <form aria-label="Follow-up draft" onSubmit={(e) => void save(e)} className="mt-4 space-y-3">
      {draft.unknown_names.length > 0 && (
        <p role="alert" className="flex items-start gap-2 rounded-md bg-recording/10 p-2 text-sm">
          <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0 text-recording" />
          <span>
            Check names: {draft.unknown_names.join(', ')}{' '}
            {draft.unknown_names.length === 1 ? "isn't" : "aren't"} a participant or an owner in the
            notes.
          </span>
        </p>
      )}
      <label className="block">
        <span className="text-xs text-muted">Subject</span>
        <input
          className={field}
          value={subject}
          maxLength={200}
          onChange={(e) => setSubject(e.target.value)}
        />
      </label>
      <label className="block">
        <span className="text-xs text-muted">Message</span>
        <textarea
          className={`${field} min-h-72 font-sans`}
          value={body}
          maxLength={20000}
          onChange={(e) => setBody(e.target.value)}
        />
      </label>
      {error && (
        <p role="alert" className="text-sm text-recording">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" disabled={!dirty || saving} className={button}>
          Save changes
        </button>
        <button type="button" onClick={() => void onCopy()} className={button}>
          <Copy aria-hidden className="size-4" /> Copy
        </button>
        {mailto ? (
          <a href={mailto} className={button}>
            <Mail aria-hidden className="size-4" /> Open in Mail
          </a>
        ) : (
          <span className="text-xs text-muted">Too long to open in Mail: use Copy.</span>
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
      <p className="text-xs text-muted">
        {recipients.length
          ? `Open in Mail addresses it to ${recipients.join(', ')}.`
          : 'No participant has an email address: add them under People, or address it in your mail app.'}
        {draft.edited
          ? ' Edited by you.'
          : draft.instruction
            ? ` Instruction: “${draft.instruction}”.`
            : ''}
      </p>
    </form>
  )
}
