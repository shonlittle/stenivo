import { useQuery } from '@tanstack/react-query'
import { RefreshCw } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { Link, useNavigate } from 'react-router'

import { AudioAppSelect } from '../components/AudioAppSelect'
import { ConsentDialog } from '../components/ConsentDialog'
import { ModelGate } from '../components/ModelGate'
import { UpcomingEvents } from '../components/UpcomingEvents'
import { getAppInfo } from '../lib/api'
import { timeRange } from '../lib/calendar'
import { createMeeting, getDevices, sessionAction } from '../lib/meetings'
import { getSettings } from '../lib/settings'
import { getTemplates, templateForType } from '../lib/templates'
import {
  MEETING_TYPES,
  type MeetingType,
  type RecordingMode,
  type UpcomingEvent,
} from '../lib/types'

const MODES: { value: RecordingMode; label: string; hint: string }[] = [
  { value: 'virtual', label: 'Virtual meeting', hint: 'Your microphone and the call audio' },
  { value: 'in_person', label: 'In person', hint: 'Microphone only' },
  { value: 'system_only', label: 'System audio', hint: 'Webinars, talks, videos' },
]

const field = 'w-full rounded-md border border-border bg-surface px-3 py-2 text-sm'

export function NewMeetingPage() {
  const navigate = useNavigate()
  const [title, setTitle] = useState('')
  const [meetingType, setMeetingType] = useState<MeetingType>('general')
  // null = the template the type picks; a string is the user's explicit choice.
  const [templateChoice, setTemplateChoice] = useState<string | null>(null)
  const [changingTemplate, setChangingTemplate] = useState(false)
  const [mode, setMode] = useState<RecordingMode>('virtual')
  const [participants, setParticipants] = useState('')
  // In person: how many people will talk ('' = not sure).
  const [people, setPeople] = useState('')
  // null = use the suggested device; a string is the user's explicit choice.
  const [micChoice, setMic] = useState<string | null>(null)
  const [systemChoice, setSystem] = useState<string | null>(null)
  // M23: null = not chosen here, '' = everything, else the only app to record.
  const [appChoice, setApp] = useState<string | null>(null)
  const [consentOpen, setConsentOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0)
  // M19: the calendar event the form was filled from.
  const [event, setEvent] = useState<UpcomingEvent | null>(null)

  const devices = useQuery({
    queryKey: ['devices', refresh],
    queryFn: () => getDevices(refresh > 0),
  })
  const info = useQuery({ queryKey: ['app-info'], queryFn: getAppInfo })
  const settings = useQuery({ queryKey: ['settings'], queryFn: getSettings })
  const voices = settings.data?.values.voice_separation ?? false
  const templates = useQuery({ queryKey: ['templates'], queryFn: getTemplates })
  const suggested = templateForType(
    meetingType,
    settings.data?.values.default_template_id ?? 'general',
  )
  const templateId = templateChoice ?? suggested
  const template = templates.data?.find((t) => t.id === templateId)

  const mic = micChoice ?? devices.data?.default_mic ?? ''
  const system = systemChoice ?? devices.data?.suggested_system ?? ''
  const tap = devices.data?.system_tap ?? null

  const needsMic = mode !== 'system_only'
  const needsSystem = mode !== 'in_person'
  const canChooseApp = needsSystem && tap !== null && system === tap

  /** Fill the title and people from a calendar event; type, template and mode stay. */
  const pick = (picked: UpcomingEvent) => {
    setEvent(picked)
    setTitle(picked.title)
    setParticipants(picked.attendees.map((a) => a.name).join(', '))
  }

  const clearEvent = () => {
    setEvent(null)
    setTitle('')
    setParticipants('')
  }

  // Emails follow the names the user kept from the event.
  const emails = new Map(
    (event?.attendees ?? []).flatMap((a) => (a.email ? [[a.name, a.email] as const] : [])),
  )

  const create = () =>
    createMeeting({
      title: title.trim() || undefined,
      meeting_type: meetingType,
      mode,
      // Unchanged: the server picks the type's template (same rule as shown here).
      ...(templateChoice ? { template_id: templateChoice } : {}),
      participants: participants
        .split(',')
        .map((p) => p.trim())
        .filter(Boolean)
        .map((display_name) => {
          const email = emails.get(display_name)
          return email ? { display_name, email } : { display_name }
        }),
      ...(event
        ? {
            event: {
              event_id: event.id,
              start: event.start,
              end: event.end,
              join_url: event.join_url,
            },
          }
        : {}),
    })

  /** M16: keep the meeting as a draft (nothing recorded) and open it to prepare. */
  const saveForLater = async () => {
    setBusy(true)
    setError(null)
    try {
      const meeting = await create()
      void navigate(`/meetings/${meeting.id}`)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  const begin = async () => {
    setConsentOpen(false)
    setBusy(true)
    setError(null)
    try {
      const meeting = await create()
      try {
        await sessionAction(meeting.id, 'start', {
          mic_device: needsMic && mic ? mic : undefined,
          system_device: needsSystem && system ? system : undefined,
          system_app: canChooseApp ? (appChoice ?? undefined) : undefined,
          expected_speakers: mode === 'in_person' && people ? Number(people) : undefined,
        })
        void navigate(`/meetings/${meeting.id}/live`)
      } catch (e) {
        // The meeting exists as a draft; let the user fix the problem there.
        void navigate(`/meetings/${meeting.id}/live`, { state: { error: (e as Error).message } })
      }
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    setConsentOpen(true)
  }

  const deviceOptions = devices.data?.devices ?? []

  return (
    <section className="mx-auto max-w-xl">
      <h1 className="text-xl font-semibold tracking-tight">New meeting</h1>
      <p className="mt-1 text-sm text-muted">
        Nothing is recorded until you press Start.{' '}
        <Link to="/meetings/import" className="text-accent underline-offset-2 hover:underline">
          Import a recording
        </Link>{' '}
        instead if you already have a file.
      </p>

      <UpcomingEvents
        enabled={settings.data?.values.calendar_enabled ?? false}
        picked={event?.id ?? null}
        onPick={pick}
      />

      <form onSubmit={submit} className="mt-6 space-y-5">
        {event && (
          <p role="status" className="flex items-center gap-2 text-sm text-muted">
            <span>From your calendar: {timeRange(event.start, event.end)}</span>
            <button
              type="button"
              onClick={clearEvent}
              className="text-accent underline-offset-2 hover:underline"
            >
              Clear
            </button>
          </p>
        )}
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Title</span>
          <input
            className={field}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Optional — a dated title is used otherwise"
            maxLength={200}
          />
        </label>

        <fieldset className="space-y-1.5">
          <legend className="text-sm font-medium">What are you recording?</legend>
          <div className="grid gap-2 sm:grid-cols-3">
            {MODES.map((m) => (
              <label
                key={m.value}
                className={`cursor-pointer rounded-md border px-3 py-2 text-sm ${
                  mode === m.value ? 'border-accent bg-accent-soft' : 'border-border bg-surface'
                }`}
              >
                <input
                  type="radio"
                  name="mode"
                  value={m.value}
                  checked={mode === m.value}
                  onChange={() => setMode(m.value)}
                  className="sr-only"
                />
                <span className="font-medium">{m.label}</span>
                <span className="block text-xs text-muted">{m.hint}</span>
              </label>
            ))}
          </div>
        </fieldset>

        <div className="grid gap-4 sm:grid-cols-2">
          {needsMic && (
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">Microphone</span>
              <select className={field} value={mic} onChange={(e) => setMic(e.target.value)}>
                <option value="">Choose…</option>
                {deviceOptions.map((d) => (
                  <option key={d.index} value={d.name}>
                    {d.name}
                    {d.is_default ? ' (default)' : ''}
                  </option>
                ))}
              </select>
            </label>
          )}
          {needsSystem && (
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">System audio</span>
              <select className={field} value={system} onChange={(e) => setSystem(e.target.value)}>
                <option value="">Choose…</option>
                {tap && <option value={tap}>{tap} — no BlackHole needed (recommended)</option>}
                {deviceOptions.map((d) => (
                  <option key={d.index} value={d.name}>
                    {d.name}
                    {d.suggested_for_system && !tap ? ' (recommended)' : ''}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        {canChooseApp && (
          <AudioAppSelect
            choice={appChoice}
            remembered={settings.data?.values.audio_app ?? null}
            onChange={setApp}
            className={field}
          />
        )}
        <div className="flex items-center justify-between text-xs text-muted">
          <span>
            {devices.isError
              ? `Could not list devices: ${devices.error.message}`
              : needsSystem && !devices.data?.suggested_system
                ? 'System audio needs macOS 14.4 or later, or BlackHole — see the README.'
                : ''}
          </span>
          <button
            type="button"
            onClick={() => setRefresh((n) => n + 1)}
            className="inline-flex items-center gap-1 hover:text-text"
          >
            <RefreshCw aria-hidden className="size-3.5" /> Refresh devices
          </button>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <label className="block space-y-1.5">
            <span className="text-sm font-medium">Type</span>
            <select
              className={field}
              value={meetingType}
              onChange={(e) => {
                setMeetingType(e.target.value as MeetingType)
                // D27: a new type brings its own template.
                setTemplateChoice(null)
                setChangingTemplate(false)
              }}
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
        </div>

        <div className="space-y-1.5" data-testid="template-choice">
          {changingTemplate ? (
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">Template</span>
              <select
                className={field}
                value={templateId}
                onChange={(e) => setTemplateChoice(e.target.value)}
              >
                {templates.data?.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                    {t.is_builtin ? '' : ' (yours)'}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <p className="text-sm">
              <span className="font-medium">Template:</span>{' '}
              <span>{template?.name ?? (templates.isError ? 'Default' : 'Loading…')}</span>{' '}
              <button
                type="button"
                onClick={() => setChangingTemplate(true)}
                disabled={!templates.data}
                className="text-accent underline-offset-2 hover:underline disabled:opacity-50"
              >
                Change
              </button>
            </p>
          )}
          {template && (
            <p className="text-xs text-muted">
              Notes: {template.definition.sections.map((s) => s.title).join(' · ')}
            </p>
          )}
        </div>

        {mode === 'in_person' && (
          <div className="space-y-1.5 sm:w-1/2">
            <label className="block space-y-1.5">
              <span className="text-sm font-medium">How many people will talk?</span>
              <select
                className={field}
                value={people}
                aria-describedby="people-hint"
                onChange={(e) => setPeople(e.target.value)}
              >
                <option value="">Not sure</option>
                {[2, 3, 4, 5, 6].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
            <p id="people-hint" className="text-xs text-muted">
              Optional. Helps tell similar voices apart (Speaker 1, Speaker 2, …).
            </p>
          </div>
        )}

        <ModelGate enabled={info.data?.processing.transcription_provider === 'local'} />
        <ModelGate kind="voices" enabled={mode === 'in_person' && voices} />

        {error && (
          <p role="alert" className="text-sm text-recording">
            {error}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-md bg-recording px-4 py-2 text-sm font-semibold text-on-recording disabled:opacity-50"
          >
            <span aria-hidden className="size-2 rounded-full bg-on-recording" />
            {busy ? 'Starting…' : 'Start recording'}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void saveForLater()}
            className="rounded-md border border-border px-4 py-2 text-sm font-medium hover:bg-accent-soft disabled:opacity-50"
          >
            Save for later
          </button>
          <span className="text-xs text-muted">
            Saves it without recording, with a brief from earlier meetings.
          </span>
        </div>
      </form>

      <ConsentDialog
        open={consentOpen}
        localTranscription={info.data?.processing.transcription_is_local ?? true}
        onConfirm={() => void begin()}
        onCancel={() => setConsentOpen(false)}
      />
    </section>
  )
}
