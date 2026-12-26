import { useQuery, useQueryClient } from '@tanstack/react-query'
import { FileAudio, Loader2, Upload } from 'lucide-react'
import { type DragEvent, type FormEvent, useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { ModelGate } from '../components/ModelGate'
import { getAppInfo } from '../lib/api'
import { formatDuration } from '../lib/format'
import {
  ACCEPT,
  createImport,
  discardUpload,
  getActiveImport,
  toLocalInput,
  uploadRecording,
} from '../lib/imports'
import { getSettings } from '../lib/settings'
import { MEETING_TYPES, type MeetingType, type UploadedFile } from '../lib/types'

const field = 'w-full rounded-md border border-border bg-surface px-3 py-2 text-sm'

/** Make a meeting from a recording made elsewhere (M24). */
export function ImportPage() {
  const navigate = useNavigate()
  const client = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const sending = useRef<AbortController | null>(null)
  const waiting = useRef<string | null>(null) // an uploaded file not imported yet
  const [upload, setUpload] = useState<UploadedFile | null>(null)
  const [reading, setReading] = useState(false)
  const [over, setOver] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [title, setTitle] = useState('')
  const [when, setWhen] = useState('')
  const [meetingType, setMeetingType] = useState<MeetingType>('general')
  const [participants, setParticipants] = useState('')
  const [people, setPeople] = useState('')

  const info = useQuery({ queryKey: ['info'], queryFn: getAppInfo })
  const settings = useQuery({ queryKey: ['settings'], queryFn: getSettings })
  const active = useQuery({
    queryKey: ['active-import'],
    queryFn: getActiveImport,
    refetchInterval: (query) => (query.state.data ? 3000 : false),
  })

  const discard = () => {
    if (waiting.current) void discardUpload(waiting.current).catch(() => undefined)
    waiting.current = null
  }

  // Leaving the page: Stenivo's copy of a file that wasn't imported goes.
  useEffect(
    () => () => {
      sending.current?.abort()
      if (waiting.current) void discardUpload(waiting.current).catch(() => undefined)
    },
    [],
  )

  const take = async (files: FileList | null) => {
    const file = files?.[0]
    if (!file || reading || busy) return
    if (files.length > 1) {
      setError('Import one file at a time.')
      return
    }
    discard()
    setUpload(null)
    setError(null)
    setReading(true)
    const controller = new AbortController()
    sending.current = controller
    try {
      const received = await uploadRecording(file, controller.signal)
      if (controller.signal.aborted) {
        void discardUpload(received.upload_id).catch(() => undefined)
        return
      }
      waiting.current = received.upload_id
      setUpload(received)
      setTitle(received.title)
      setWhen(toLocalInput(new Date(received.recorded_at ?? file.lastModified)))
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message)
    } finally {
      if (!controller.signal.aborted) setReading(false)
    }
  }

  const drop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    void take(e.dataTransfer.files)
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (!upload) return
    setBusy(true)
    setError(null)
    try {
      const meeting = await createImport({
        upload_id: upload.upload_id,
        title: title.trim(),
        recorded_at: new Date(when).toISOString(),
        meeting_type: meetingType,
        participants: participants
          .split(',')
          .map((p) => p.trim())
          .filter(Boolean)
          .map((display_name) => ({ display_name })),
        expected_speakers: people ? Number(people) : undefined,
      })
      waiting.current = null
      void client.invalidateQueries({ queryKey: ['meetings'] })
      void client.invalidateQueries({ queryKey: ['active-import'] })
      void navigate(`/meetings/${meeting.id}`)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <section className="mx-auto max-w-xl">
      <h1 className="text-xl font-semibold tracking-tight">Import a recording</h1>
      <p className="mt-1 text-sm text-muted">
        Make a meeting from an audio or video file, such as a phone memo. It is transcribed on this
        Mac, and your file is not changed. Import only recordings you are allowed to use.
      </p>

      {active.data && (
        <p role="status" className="mt-4 rounded-md border border-border bg-surface p-3 text-sm">
          Another recording is being imported.{' '}
          <Link to={`/meetings/${active.data.meeting_id}`} className="text-accent underline">
            See how far it is
          </Link>
        </p>
      )}

      <form onSubmit={(e) => void submit(e)} className="mt-6 space-y-5">
        <div
          data-testid="drop-area"
          onDragOver={(e) => {
            e.preventDefault()
            setOver(true)
          }}
          onDragLeave={() => setOver(false)}
          onDrop={drop}
          className={`rounded-lg border-2 border-dashed p-6 text-center text-sm ${
            over ? 'border-accent bg-accent-soft' : 'border-border bg-surface'
          }`}
        >
          {reading ? (
            <p role="status" className="inline-flex items-center gap-2">
              <Loader2 aria-hidden className="size-4 animate-spin" /> Reading the file…
            </p>
          ) : upload ? (
            <p role="status" className="inline-flex items-center gap-2">
              <FileAudio aria-hidden className="size-4" /> Ready to import:{' '}
              {formatDuration(upload.duration_ms)} of sound
            </p>
          ) : (
            <p>Drop a file here, or</p>
          )}
          {!reading && (
            <div className="mt-3">
              <button
                type="button"
                disabled={busy}
                onClick={() => input.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-md border border-border px-3 py-1.5 font-medium hover:bg-accent-soft disabled:opacity-50"
              >
                <Upload aria-hidden className="size-4" />
                {upload ? 'Choose another file' : 'Choose a file'}
              </button>
            </div>
          )}
          <p className="mt-3 text-xs text-muted">
            m4a, mp3, wav, aiff, flac, ogg, opus, mp4 or mov · up to 6 hours and 2 GB
          </p>
          <input
            ref={input}
            type="file"
            accept={ACCEPT}
            aria-label="Recording file"
            className="sr-only"
            tabIndex={-1}
            onChange={(e) => {
              void take(e.target.files)
              e.target.value = '' // so the same file can be chosen again
            }}
          />
        </div>

        {upload?.notice && (
          <p role="alert" className="rounded-md border border-warning/40 bg-warning/10 p-3 text-sm">
            {upload.notice}
          </p>
        )}

        {upload && (
          <>
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">Title</span>
              <input
                className={field}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                maxLength={200}
                required
              />
            </label>
            <div className="space-y-1.5">
              <label className="block space-y-1.5">
                <span className="text-sm font-medium">Recorded on</span>
                <input
                  type="datetime-local"
                  className={field}
                  value={when}
                  onChange={(e) => setWhen(e.target.value)}
                  aria-describedby="when-hint"
                  required
                />
              </label>
              <p id="when-hint" className="text-xs text-muted">
                {upload.recorded_at
                  ? 'From the file.'
                  : "The file doesn't say, so this is when it was last changed."}{' '}
                “Tomorrow” or “by Friday” in the recording is read from this day.
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <label className="block space-y-1.5">
                <span className="text-sm font-medium">Type</span>
                <select
                  className={field}
                  value={meetingType}
                  onChange={(e) => setMeetingType(e.target.value as MeetingType)}
                >
                  {MEETING_TYPES.map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <div>
                <label className="block space-y-1.5">
                  <span className="text-sm font-medium">Participants</span>
                  <input
                    className={field}
                    value={participants}
                    onChange={(e) => setParticipants(e.target.value)}
                    placeholder="Optional, comma-separated"
                    aria-describedby="participants-hint"
                  />
                </label>
                <p id="participants-hint" className="mt-1 text-xs text-muted">
                  Helps the transcript spell their names right.
                </p>
              </div>
              <label className="block space-y-1.5">
                <span className="text-sm font-medium">How many people talk?</span>
                <select
                  className={field}
                  value={people}
                  onChange={(e) => setPeople(e.target.value)}
                >
                  <option value="">Not sure</option>
                  {[1, 2, 3, 4, 5, 6].map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </>
        )}

        <ModelGate enabled={info.data?.processing.transcription_provider === 'local'} />
        <ModelGate kind="voices" enabled={settings.data?.values.voice_separation ?? false} />

        {error && (
          <p role="alert" className="text-sm text-recording">
            {error}
          </p>
        )}

        {upload && (
          <button
            type="submit"
            disabled={busy || Boolean(active.data)}
            className="rounded-md bg-accent px-4 py-2 text-sm font-semibold text-on-accent disabled:opacity-50"
          >
            {busy ? 'Starting…' : 'Import'}
          </button>
        )}
      </form>
    </section>
  )
}
