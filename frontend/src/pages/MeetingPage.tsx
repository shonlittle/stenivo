import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, DoorOpen, Loader2, Trash2, Video, WifiOff } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Group, Panel, Separator } from 'react-resizable-panels'
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router'

import { AiNotesPanel } from '../components/AiNotesPanel'
import { ChatPanel } from '../components/ChatPanel'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { ConsentDialog } from '../components/ConsentDialog'
import { EndCheckBanner } from '../components/EndCheckBanner'
import { ExportMenu } from '../components/ExportMenu'
import { FollowupPanel } from '../components/FollowupPanel'
import { ImportBanner } from '../components/ImportBanner'
import { LevelMeter } from '../components/LevelMeter'
import { ManualNotes } from '../components/ManualNotes'
import { OneAppBanner } from '../components/OneAppBanner'
import { PeoplePanel } from '../components/PeoplePanel'
import { PrepPanel } from '../components/PrepPanel'
import { TopicChips } from '../components/TopicChips'
import { RecordingBadge, SessionControls } from '../components/SessionControls'
import { TranscriptView } from '../components/TranscriptView'
import { useLiveMeeting } from '../hooks/useLiveMeeting'
import { useMediaQuery } from '../hooks/useMediaQuery'
import { useNow } from '../hooks/useNow'
import { formatDateTime, formatDuration, formatTime } from '../lib/format'
import { cancelImport, retryImport } from '../lib/imports'
import { elapsedMs, endCountdown, formatClock } from '../lib/live'
import {
  deleteMeeting,
  deleteNote,
  getMeeting,
  keepRecording,
  patchNote,
  refreshNotes,
  renameMeeting,
  recordEverything,
  sessionAction,
} from '../lib/meetings'
import { getMeetingTemplate } from '../lib/templates'
import {
  MEETING_TYPES,
  type MeetingDetail,
  type MeetingStatus,
  type NotePatch,
  type SessionAction,
  type SourceName,
} from '../lib/types'

type TabKey = 'transcript' | 'ai' | 'ask' | 'followup' | 'prep' | 'notes' | 'people' | 'details'

const TAB_LABELS: Record<TabKey, string> = {
  transcript: 'Transcript',
  ai: 'AI notes',
  ask: 'Ask',
  followup: 'Follow-up',
  prep: 'Prep',
  notes: 'My notes',
  people: 'People',
  details: 'Details',
}

/** After recording ends the page becomes a tabbed review of the meeting. */
const REVIEW = new Set<MeetingStatus>(['finalizing', 'completed', 'needs_attention'])
const REVIEW_TABS: TabKey[] = [
  'ai',
  'ask',
  'followup',
  'prep',
  'transcript',
  'notes',
  'people',
  'details',
]
const SIDE_TABS: TabKey[] = ['ai', 'ask', 'prep', 'notes']
/** A meeting saved for later (M16): get ready, fix the details, then Start. */
const DRAFT_TABS: TabKey[] = ['prep', 'people', 'details']

const SOURCES_BY_MODE: Record<string, SourceName[]> = {
  virtual: ['mic', 'system'],
  in_person: ['mic'],
  system_only: ['system'],
}

export function MeetingPage() {
  const { id = '' } = useParams()
  const meeting = useQuery({ queryKey: ['meeting', id], queryFn: () => getMeeting(id) })
  if (meeting.isError) {
    return (
      <p role="alert" className="text-recording">
        {meeting.error.message}
      </p>
    )
  }
  if (!meeting.data) return <p className="text-muted">Loading…</p>
  return <Meeting key={id} meeting={meeting.data} />
}

function Meeting({ meeting }: { meeting: MeetingDetail }) {
  const location = useLocation()
  const navigate = useNavigate()
  const client = useQueryClient()
  const { state, connection, applySnapshot, reloadNotes, reloadTranscript } = useLiveMeeting(
    meeting.id,
  )
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(
    (location.state as { error?: string } | null)?.error ?? null,
  )
  const [consentOpen, setConsentOpen] = useState(false)
  const [tab, setTab] = useState<TabKey>(
    REVIEW.has(meeting.status) ? 'ai' : meeting.status === 'draft' ? 'prep' : 'transcript',
  )
  const narrow = useMediaQuery('(max-width: 720px)')
  const [highlight, setHighlight] = useState<{ id: number } | null>(null)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmCancel, setConfirmCancel] = useState(false)
  // The headings come from the meeting's template (its frozen copy once recording started).
  const template = useQuery({
    queryKey: ['meeting-template', meeting.id, meeting.template_id, meeting.template_locked],
    queryFn: () => getMeetingTemplate(meeting.id),
  })

  const snapshot = state.snapshot
  const status = snapshot?.status ?? meeting.status
  const recording = status === 'recording'
  const review = REVIEW.has(status)
  const draft = status === 'draft'
  const now = useNow(recording && Boolean(snapshot?.live))

  const run = async (action: SessionAction) => {
    if (action === 'start') {
      setConsentOpen(true)
      return
    }
    setBusy(true)
    setError(null)
    try {
      applySnapshot(await sessionAction(meeting.id, action))
      void client.invalidateQueries({ queryKey: ['active-session'] })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const keep = async (stopAsking: boolean) => {
    setBusy(true)
    setError(null)
    try {
      applySnapshot(await keepRecording(meeting.id, stopAsking))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const widen = async () => {
    setBusy(true)
    setError(null)
    try {
      applySnapshot(await recordEverything(meeting.id))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  // Recording ended here (Stop, or stopped by itself): re-read how it ended.
  const settled = review && !REVIEW.has(meeting.status)
  useEffect(() => {
    if (settled) void client.invalidateQueries({ queryKey: ['meeting', meeting.id] })
  }, [settled, client, meeting.id])

  const start = async () => {
    setConsentOpen(false)
    setBusy(true)
    setError(null)
    try {
      applySnapshot(await sessionAction(meeting.id, 'start'))
      void client.invalidateQueries({ queryKey: ['active-session'] })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const startById = useMemo(
    () => new Map(state.segments.map((s) => [s.id, s.start_ms])),
    [state.segments],
  )
  const segmentStart = useCallback((id: number) => startById.get(id), [startById])

  const jump = (segmentId: number) => {
    if (narrow || review) setTab('transcript')
    setHighlight({ id: segmentId })
  }

  // ?segment=N (a citation from Ask) opens the transcript at that line once it has loaded.
  // Adjusted during render rather than in an effect, so there is no extra render pass.
  const [params] = useSearchParams()
  const linked = Number(params.get('segment')) || null
  const [linkShown, setLinkShown] = useState<number | null>(null)
  if (linked !== null && linkShown !== linked && startById.has(linked)) {
    setLinkShown(linked)
    if (narrow || review) setTab('transcript')
    setHighlight({ id: linked })
  }

  const retry = async () => {
    setBusy(true)
    setError(null)
    try {
      await retryImport(meeting.id)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  /** ``cancelImport`` deletes the meeting too: half a transcript helps nobody. */
  const remove = async (how: (id: string) => Promise<unknown>) => {
    setBusy(true)
    try {
      await how(meeting.id)
      client.removeQueries({ queryKey: ['meeting', meeting.id] })
      void client.invalidateQueries({ queryKey: ['meetings'] })
      void navigate('/meetings')
    } catch (e) {
      setError((e as Error).message)
      setConfirmDelete(false)
      setConfirmCancel(false)
      setBusy(false)
    }
  }

  const onPatch = async (noteId: number, patch: NotePatch) => {
    await patchNote(meeting.id, noteId, patch)
    await reloadNotes()
  }
  const onDelete = async (noteId: number) => {
    await deleteNote(meeting.id, noteId)
    await reloadNotes()
  }
  const onRefresh = () => {
    refreshNotes(meeting.id).catch((e: Error) => setError(e.message))
  }

  const warnings = Object.entries(state.sources).flatMap(([, live]) =>
    Object.entries(live?.warnings ?? {}).map(([code, message]) => ({ code, message })),
  )

  // Only one app's sound is recorded (M23); null = everything.
  const onlyApp = snapshot?.live
    ? (snapshot.sources.find((s) => s.source === 'system')?.app ?? null)
    : null

  const transcript = (
    <TranscriptView
      segments={state.segments}
      interims={state.interims}
      highlight={highlight}
      emptyHint={
        recording
          ? 'Listening… text appears a moment after people speak.'
          : status === 'importing'
            ? 'The transcript fills in as the recording is read.'
            : 'No transcript yet.'
      }
    />
  )
  const notes = <ManualNotes meetingId={meeting.id} initial={meeting.manual_notes} />
  const ask = <ChatPanel meetingId={meeting.id} segmentStart={segmentStart} onJump={jump} />
  const aiNotes = (
    <AiNotesPanel
      sections={template.data?.definition.sections}
      notes={state.notes}
      status={state.notesStatus}
      live={Boolean(snapshot?.live)}
      importing={status === 'importing'}
      segmentStart={segmentStart}
      onJump={jump}
      onRefresh={onRefresh}
      onPatch={onPatch}
      onDelete={onDelete}
    />
  )

  const prep = <PrepPanel meetingId={meeting.id} />
  // Who the meeting is with decides which earlier meetings the Prep tab uses.
  const people = (
    <PeoplePanel
      meeting={meeting}
      onChanged={() => {
        void reloadTranscript()
        void client.invalidateQueries({ queryKey: ['prep', meeting.id] })
      }}
    />
  )
  const details = <Details meeting={meeting} status={status} />

  const sideTab: TabKey = SIDE_TABS.includes(tab) ? tab : 'ai'
  const sidePanel = (key: TabKey) =>
    key === 'ask' ? ask : key === 'notes' ? notes : key === 'prep' ? prep : aiNotes

  return (
    <div className="-m-6 flex h-[calc(100%+3rem)] flex-col">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border bg-surface px-4 py-2.5">
        <EditableTitle meetingId={meeting.id} initial={meeting.title} />
        <RecordingBadge status={status} />
        <time className="font-mono text-sm tabular-nums" aria-label="Elapsed time">
          {formatClock(elapsedMs(state, now))}
        </time>
        <div className="flex items-center gap-4">
          {(SOURCES_BY_MODE[meeting.mode] ?? []).map((name) => (
            <LevelMeter key={name} name={name} live={state.sources[name]} />
          ))}
        </div>
        <div className="ml-auto flex items-center gap-2">
          {status !== 'draft' && <ExportMenu meetingId={meeting.id} />}
          {(review || draft) && (
            <button
              type="button"
              aria-label="Delete meeting"
              title={status === 'finalizing' ? 'Wait until the summary is written' : 'Delete'}
              disabled={busy || status === 'finalizing'}
              onClick={() => setConfirmDelete(true)}
              className="rounded-md border border-border p-1.5 text-muted hover:text-recording disabled:opacity-40"
            >
              <Trash2 aria-hidden className="size-4" />
            </button>
          )}
          {snapshot && (
            <SessionControls
              status={status}
              allowed={snapshot.allowed_actions}
              busy={busy}
              onAction={(a) => void run(a)}
            />
          )}
        </div>
      </header>

      {status === 'completed' && (
        <div className="border-b border-border px-4 py-1.5">
          <TopicChips meetingId={meeting.id} />
        </div>
      )}

      <div className="space-y-1 px-4 pt-2 empty:hidden">
        {recording && state.endCheck && (
          <EndCheckBanner
            check={state.endCheck}
            secondsLeft={endCountdown(state, now)}
            busy={busy}
            onStop={() => void run('stop')}
            onKeep={(stopAsking) => void keep(stopAsking)}
          />
        )}
        {error && <Banner tone="error">{error}</Banner>}
        {connection === 'reconnecting' && (
          <Banner tone="warning" icon={<WifiOff aria-hidden className="size-4" />}>
            Reconnecting to Stenivo… recording continues in the background.
          </Banner>
        )}
        {status === 'interrupted' && (
          <Banner tone="warning">
            This meeting was interrupted. Its transcript so far is saved —{' '}
            {meeting.mode === 'imported' ? '' : 'resume recording or '}finish the meeting.
          </Banner>
        )}
        {status === 'importing' && (
          <ImportBanner
            progress={snapshot?.importing ?? null}
            busy={busy}
            onCancel={() => setConfirmCancel(true)}
            onRetry={() => void retry()}
          />
        )}
        {status === 'finalizing' && (
          <Banner tone="info" icon={<Loader2 aria-hidden className="size-4 animate-spin" />}>
            Writing the summary and tidying up the notes. You can leave this page or start another
            meeting meanwhile.
          </Banner>
        )}
        {status === 'needs_attention' && (
          <Banner tone="warning">
            {snapshot?.attention ??
              "The summary couldn't be written. Your transcript and notes are saved."}{' '}
            Use Retry summary to try again.
          </Banner>
        )}
        {review && meeting.stop_reason === 'auto' && (
          <Banner tone="info" icon={<DoorOpen aria-hidden className="size-4" />}>
            Stopped automatically: nobody answered “Has the meeting ended?”.{' '}
            {meeting.last_speech_at
              ? `Nobody had spoken since ${formatTime(meeting.last_speech_at)}.`
              : 'Nobody spoke during the recording.'}
          </Banner>
        )}
        {state.transcription.state === 'degraded' && (
          <Banner tone="warning">{state.transcription.message ?? 'Transcription paused'}</Banner>
        )}
        {warnings.map((w) => (
          <Banner key={w.code} tone="warning">
            {w.message}
          </Banner>
        ))}
        {onlyApp && <OneAppBanner app={onlyApp} busy={busy} onWiden={() => void widen()} />}
      </div>

      <div className="min-h-0 flex-1">
        {review ? (
          <div className="flex h-full flex-col">
            <Tabs id="review" tabs={REVIEW_TABS} tab={tab} onChange={setTab} />
            <div {...panelProps('review', tab)} className="mx-auto min-h-0 w-full max-w-4xl flex-1">
              {
                {
                  ai: aiNotes,
                  ask,
                  followup: <FollowupPanel meetingId={meeting.id} />,
                  prep,
                  transcript,
                  notes,
                  people,
                  details,
                }[tab]
              }
            </div>
          </div>
        ) : draft ? (
          <div className="flex h-full flex-col">
            <Tabs id="draft" tabs={DRAFT_TABS} tab={tab} onChange={setTab} />
            <div {...panelProps('draft', tab)} className="mx-auto min-h-0 w-full max-w-4xl flex-1">
              {tab === 'people' ? people : tab === 'details' ? details : prep}
            </div>
          </div>
        ) : narrow ? (
          <div className="flex h-full flex-col">
            <Tabs id="narrow" tabs={['transcript', ...SIDE_TABS]} tab={tab} onChange={setTab} />
            <div {...panelProps('narrow', tab)} className="min-h-0 flex-1">
              {tab === 'transcript' ? transcript : sidePanel(tab)}
            </div>
          </div>
        ) : (
          <Group orientation="horizontal" className="h-full">
            <Panel defaultSize="58" minSize="30">
              {transcript}
            </Panel>
            <Separator className="w-1 bg-border transition-colors hover:bg-accent" />
            <Panel defaultSize="42" minSize="25">
              <div className="flex h-full flex-col">
                <Tabs id="side" tabs={SIDE_TABS} tab={sideTab} onChange={setTab} />
                <div {...panelProps('side', sideTab)} className="min-h-0 flex-1">
                  {sidePanel(sideTab)}
                </div>
              </div>
            </Panel>
          </Group>
        )}
      </div>

      <ConfirmDialog
        open={confirmDelete}
        title="Delete this meeting?"
        confirmLabel="Delete"
        danger
        busy={busy}
        onConfirm={() => void remove(deleteMeeting)}
        onCancel={() => setConfirmDelete(false)}
      >
        <p>
          Its transcript, notes, summary and any recorded audio are deleted from this Mac. This
          cannot be undone.
        </p>
      </ConfirmDialog>

      <ConfirmDialog
        open={confirmCancel}
        title="Cancel this import?"
        confirmLabel="Cancel import"
        danger
        busy={busy}
        onConfirm={() => void remove(cancelImport)}
        onCancel={() => setConfirmCancel(false)}
      >
        <p>
          The meeting and what was transcribed so far are deleted. Your own file is not touched.
        </p>
      </ConfirmDialog>

      <ConsentDialog
        open={consentOpen}
        localTranscription={snapshot?.transcription?.is_local ?? true}
        onConfirm={() => void start()}
        onCancel={() => setConsentOpen(false)}
      />
    </div>
  )
}

function panelProps(id: string, tab: TabKey) {
  return { role: 'tabpanel', id: `${id}-panel`, 'aria-labelledby': `${id}-tab-${tab}` }
}

/** WAI-ARIA tabs: one tab stop, arrow keys / Home / End move between tabs. */
function Tabs({
  id,
  tabs,
  tab,
  onChange,
}: {
  id: string
  tabs: TabKey[]
  tab: TabKey
  onChange: (t: TabKey) => void
}) {
  const move = (e: React.KeyboardEvent, index: number) => {
    const next = {
      ArrowRight: (index + 1) % tabs.length,
      ArrowLeft: (index - 1 + tabs.length) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[e.key]
    if (next === undefined) return
    e.preventDefault()
    const key = tabs[next]
    if (!key) return
    onChange(key)
    document.getElementById(`${id}-tab-${key}`)?.focus()
  }
  return (
    <div role="tablist" className="flex gap-1 overflow-x-auto border-b border-border px-3">
      {tabs.map((key, index) => (
        <button
          key={key}
          id={`${id}-tab-${key}`}
          type="button"
          role="tab"
          aria-selected={tab === key}
          aria-controls={`${id}-panel`}
          tabIndex={tab === key ? 0 : -1}
          onClick={() => onChange(key)}
          onKeyDown={(e) => move(e, index)}
          className={`shrink-0 border-b-2 px-2 py-2 text-sm ${
            tab === key ? 'border-accent font-medium text-text' : 'border-transparent text-muted'
          }`}
        >
          {TAB_LABELS[key]}
        </button>
      ))}
    </div>
  )
}

function Details({ meeting, status }: { meeting: MeetingDetail; status: MeetingStatus }) {
  const rows: [string, string][] = [
    ['Type', MEETING_TYPES.find(([v]) => v === meeting.meeting_type)?.[1] ?? meeting.meeting_type],
    ['Template', meeting.template_name],
    ...(meeting.scheduled_start && meeting.scheduled_end
      ? ([['Scheduled', scheduled(meeting.scheduled_start, meeting.scheduled_end)]] as [
          string,
          string,
        ][])
      : []),
    [meeting.mode === 'imported' ? 'Imported' : 'Created', formatDateTime(meeting.created_at)],
    ['Started', meeting.started_at ? formatDateTime(meeting.started_at) : '—'],
    ['Ended', meeting.ended_at ? formatDateTime(meeting.ended_at) : '—'],
    ['Duration', formatDuration(meeting.duration_ms)],
    ['Status', status.replace('_', ' ')],
    ['Transcript lines', String(meeting.counts.transcript_segments)],
    ['Notes', `${meeting.counts.notes} (${meeting.counts.action_items} action items)`],
    ['Transcription', meeting.transcription_provider ?? '—'],
    ['AI notes', providerName(meeting.llm_provider)],
    [
      'Processing',
      meeting.used_external_processing
        ? 'Some data was sent to an external provider'
        : 'Everything stayed on this Mac',
    ],
  ]
  return (
    <dl className="grid h-full grid-cols-[10rem_1fr] content-start gap-x-4 gap-y-2 overflow-y-auto px-4 py-3 text-sm">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted">{label}</dt>
          <dd>
            {value}
            {label === 'Scheduled' && meeting.join_url && (
              <a
                href={meeting.join_url}
                target="_blank"
                rel="noopener noreferrer"
                className="ml-3 inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs font-medium hover:bg-accent-soft"
              >
                <Video aria-hidden className="size-3.5" /> Join
              </a>
            )}
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** "Dec 19, 10:00 AM–10:30 AM" (the end's date when it differs). */
function scheduled(start: string, end: string): string {
  const sameDay = new Date(start).toDateString() === new Date(end).toDateString()
  return `${formatDateTime(start)}–${sameDay ? formatTime(end) : formatDateTime(end)}`
}

function Banner({
  tone,
  icon,
  children,
}: {
  tone: 'warning' | 'error' | 'info'
  icon?: React.ReactNode
  children: React.ReactNode
}) {
  const style = {
    error: 'border-recording/40 bg-recording/10 text-recording',
    warning: 'border-warning/40 bg-warning/10',
    info: 'border-border bg-surface text-muted',
  }[tone]
  return (
    <div
      role={tone === 'info' ? 'status' : 'alert'}
      className={`flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm ${style}`}
    >
      {icon ?? <AlertTriangle aria-hidden className="size-4 shrink-0" />}
      <span>{children}</span>
    </div>
  )
}

function EditableTitle({ meetingId, initial }: { meetingId: string; initial: string }) {
  const client = useQueryClient()
  const [title, setTitle] = useState(initial)
  const [saved, setSaved] = useState(initial)
  const commit = () => {
    const next = title.trim()
    if (!next) {
      setTitle(saved)
      return
    }
    if (next !== saved) {
      void renameMeeting(meetingId, next).then(() => {
        setSaved(next)
        // The title decides which meetings count as the same series (M16).
        void client.invalidateQueries({ queryKey: ['prep', meetingId] })
      })
    }
  }
  return (
    <input
      aria-label="Meeting title"
      value={title}
      maxLength={200}
      onChange={(e) => setTitle(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.currentTarget.blur()
      }}
      className="min-w-0 flex-1 basis-48 rounded bg-transparent px-1 text-base font-semibold outline-none focus:bg-bg"
    />
  )
}

const PROVIDER_NAMES: Record<string, string> = {
  anthropic: 'Anthropic Claude',
  ollama: 'On this Mac (Ollama)',
  fake: 'Demo notes',
}

function providerName(provider: string | null): string {
  if (!provider) return '—'
  return PROVIDER_NAMES[provider] ?? provider
}
