import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Loader2, WifiOff } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { Group, Panel, Separator } from 'react-resizable-panels'
import { useLocation, useParams } from 'react-router'

import { AiNotesPanel } from '../components/AiNotesPanel'
import { ConsentDialog } from '../components/ConsentDialog'
import { ExportMenu } from '../components/ExportMenu'
import { LevelMeter } from '../components/LevelMeter'
import { ManualNotes } from '../components/ManualNotes'
import { RecordingBadge, SessionControls } from '../components/SessionControls'
import { TranscriptView } from '../components/TranscriptView'
import { useLiveMeeting } from '../hooks/useLiveMeeting'
import { useMediaQuery } from '../hooks/useMediaQuery'
import { useNow } from '../hooks/useNow'
import { elapsedMs, formatClock } from '../lib/live'
import {
  deleteNote,
  getMeeting,
  patchNote,
  refreshNotes,
  renameMeeting,
  sessionAction,
} from '../lib/meetings'
import type { MeetingDetail, NotePatch, SessionAction, SourceName } from '../lib/types'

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
  const client = useQueryClient()
  const { state, connection, applySnapshot, reloadNotes } = useLiveMeeting(meeting.id)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(
    (location.state as { error?: string } | null)?.error ?? null,
  )
  const [consentOpen, setConsentOpen] = useState(false)
  const [tab, setTab] = useState<'transcript' | 'ai' | 'notes'>('transcript')
  const narrow = useMediaQuery('(max-width: 720px)')
  const [highlight, setHighlight] = useState<{ id: number } | null>(null)

  const snapshot = state.snapshot
  const status = snapshot?.status ?? meeting.status
  const recording = status === 'recording'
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
    if (narrow) setTab('transcript')
    setHighlight({ id: segmentId })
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

  const transcript = (
    <TranscriptView
      segments={state.segments}
      interims={state.interims}
      highlight={highlight}
      emptyHint={
        recording ? 'Listening… text appears a moment after people speak.' : 'No transcript yet.'
      }
    />
  )
  const notes = <ManualNotes meetingId={meeting.id} initial={meeting.manual_notes} />
  const aiNotes = (
    <AiNotesPanel
      notes={state.notes}
      status={state.notesStatus}
      live={Boolean(snapshot?.live)}
      segmentStart={segmentStart}
      onJump={jump}
      onRefresh={onRefresh}
      onPatch={onPatch}
      onDelete={onDelete}
    />
  )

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

      <div className="space-y-1 px-4 pt-2 empty:hidden">
        {error && <Banner tone="error">{error}</Banner>}
        {connection === 'reconnecting' && (
          <Banner tone="warning" icon={<WifiOff aria-hidden className="size-4" />}>
            Reconnecting to Stenivo… recording continues in the background.
          </Banner>
        )}
        {status === 'interrupted' && (
          <Banner tone="warning">
            This meeting was interrupted. Its transcript so far is saved — resume recording or
            finish the meeting.
          </Banner>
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
        {state.transcription.state === 'degraded' && (
          <Banner tone="warning">{state.transcription.message ?? 'Transcription paused'}</Banner>
        )}
        {warnings.map((w) => (
          <Banner key={w.code} tone="warning">
            {w.message}
          </Banner>
        ))}
      </div>

      <div className="min-h-0 flex-1">
        {narrow ? (
          <div className="flex h-full flex-col">
            <Tabs tab={tab} onChange={setTab} />
            <div className="min-h-0 flex-1">
              {tab === 'transcript' ? transcript : tab === 'ai' ? aiNotes : notes}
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
                <Tabs tab={tab === 'transcript' ? 'ai' : tab} onChange={setTab} hideTranscript />
                <div className="min-h-0 flex-1">{tab === 'notes' ? notes : aiNotes}</div>
              </div>
            </Panel>
          </Group>
        )}
      </div>

      <ConsentDialog
        open={consentOpen}
        localTranscription={snapshot?.transcription?.is_local ?? true}
        onConfirm={() => void start()}
        onCancel={() => setConsentOpen(false)}
      />
    </div>
  )
}

function Tabs({
  tab,
  onChange,
  hideTranscript = false,
}: {
  tab: 'transcript' | 'ai' | 'notes'
  onChange: (t: 'transcript' | 'ai' | 'notes') => void
  hideTranscript?: boolean
}) {
  const all = [
    ['transcript', 'Transcript'],
    ['ai', 'AI notes'],
    ['notes', 'My notes'],
  ] as const
  return (
    <div role="tablist" className="flex gap-1 border-b border-border px-3">
      {all
        .filter(([key]) => !(hideTranscript && key === 'transcript'))
        .map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            onClick={() => onChange(key)}
            className={`border-b-2 px-2 py-2 text-sm ${
              tab === key ? 'border-accent font-medium text-text' : 'border-transparent text-muted'
            }`}
          >
            {label}
          </button>
        ))}
    </div>
  )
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
  const [title, setTitle] = useState(initial)
  const [saved, setSaved] = useState(initial)
  const commit = () => {
    const next = title.trim()
    if (!next) {
      setTitle(saved)
      return
    }
    if (next !== saved) {
      void renameMeeting(meetingId, next).then(() => setSaved(next))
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
