import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { formatDateTime } from '../lib/format'
import { getRetention, previewRetention, runRetention } from '../lib/settings'
import type { RetentionPreview, UserSettings } from '../lib/types'
import { ConfirmDialog } from './ConfirmDialog'

const AUDIO_DAYS: [number, string][] = [
  [1, '1 day'],
  [7, '7 days'],
  [30, '30 days'],
  [90, '90 days'],
  [365, '1 year'],
  [3650, '10 years'],
]

const MEETING_DAYS: [number | null, string][] = [
  [null, 'Forever'],
  [30, '30 days'],
  [90, '90 days'],
  [180, '6 months'],
  [365, '1 year'],
  [730, '2 years'],
  [1825, '5 years'],
]

type Patch = Partial<Pick<UserSettings, 'audio_retention_days' | 'meeting_retention_days'>>

interface Props {
  values: UserSettings
  locked: ReadonlySet<string>
  save: (patch: Partial<UserSettings>) => Promise<void>
  field: string
}

function withCurrent<T>(options: [T, string][], current: T, label: (v: T) => string) {
  return options.some(([v]) => v === current) ? options : [...options, [current, label(current)]]
}

/**
 * Raw-audio and meeting retention. Shortening either one deletes data the
 * next time the job runs (right after saving), so we preview and confirm.
 */
export function RetentionSettings({ values, locked, save, field }: Props) {
  const client = useQueryClient()
  const [pending, setPending] = useState<{ patch: Patch; preview: RetentionPreview } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const status = useQuery({ queryKey: ['retention'], queryFn: getRetention })

  const apply = async (patch: Patch) => {
    await save(patch)
    // The job runs right after a retention change; show its result shortly.
    setTimeout(() => void client.invalidateQueries({ queryKey: ['retention'] }), 800)
  }

  const change = async (patch: Patch) => {
    setError(null)
    const next = { ...values, ...patch }
    try {
      const preview = await previewRetention(next.audio_retention_days, next.meeting_retention_days)
      if (preview.audio_files > 0 || preview.meetings > 0) {
        setPending({ patch, preview })
        return
      }
      await apply(patch)
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const confirm = async () => {
    if (!pending) return
    setBusy(true)
    try {
      await apply(pending.patch)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
      setPending(null)
    }
  }

  const cleanNow = async () => {
    setBusy(true)
    setError(null)
    try {
      client.setQueryData(['retention'], await runRetention())
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const audioOptions = withCurrent(
    AUDIO_DAYS,
    values.audio_retention_days ?? 3650,
    (d) => `${d} days`,
  )
  const meetingOptions = withCurrent(MEETING_DAYS, values.meeting_retention_days, (d) =>
    d === null ? 'Forever' : `${d} days`,
  )
  const last = status.data

  return (
    <div className="space-y-4">
      <label className="flex items-start gap-2 text-sm">
        <input
          type="checkbox"
          className="mt-0.5"
          checked={values.keep_raw_audio}
          disabled={locked.has('keep_raw_audio')}
          onChange={(e) => void save({ keep_raw_audio: e.target.checked })}
        />
        <span>
          <span className="font-medium">Keep raw audio</span>
          <span className="block text-xs text-muted">
            Off by default: only the transcript is kept. When on, audio is saved as FLAC on this Mac
            for the period below.
          </span>
        </span>
      </label>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Delete raw audio after</span>
          <select
            className={field}
            value={values.audio_retention_days ?? 3650}
            disabled={locked.has('audio_retention_days')}
            onChange={(e) => void change({ audio_retention_days: Number(e.target.value) })}
          >
            {audioOptions.map(([days, label]) => (
              <option key={days} value={days}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="block space-y-1.5">
          <span className="text-sm font-medium">Delete completed meetings after</span>
          <select
            className={field}
            value={values.meeting_retention_days ?? ''}
            disabled={locked.has('meeting_retention_days')}
            onChange={(e) =>
              void change({
                meeting_retention_days: e.target.value ? Number(e.target.value) : null,
              })
            }
          >
            {meetingOptions.map(([days, label]) => (
              <option key={days ?? 'forever'} value={days ?? ''}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
        <span role="status">
          {last?.last_run_at
            ? `Last clean-up ${formatDateTime(last.last_run_at)}: removed ${last.meetings_deleted} meetings and ${last.audio_files_deleted} audio files.`
            : 'Clean-up runs at launch and once a day.'}
        </span>
        <button
          type="button"
          disabled={busy}
          onClick={() => void cleanNow()}
          className="rounded-md border border-border px-2.5 py-1 text-xs text-text disabled:opacity-40"
        >
          Clean up now
        </button>
      </div>
      {error && (
        <p role="alert" className="text-xs text-recording">
          {error}
        </p>
      )}

      <ConfirmDialog
        open={pending !== null}
        title="Delete old data now?"
        confirmLabel="Save and delete"
        danger
        busy={busy}
        onConfirm={() => void confirm()}
        onCancel={() => setPending(null)}
      >
        <p>With this setting, Stenivo deletes right away:</p>
        <ul className="list-disc pl-5">
          {pending && pending.preview.meetings > 0 && (
            <li>
              {pending.preview.meetings} completed{' '}
              {pending.preview.meetings === 1 ? 'meeting' : 'meetings'}, with their transcripts and
              notes
            </li>
          )}
          {pending && pending.preview.audio_files > 0 && (
            <li>
              {pending.preview.audio_files} raw audio{' '}
              {pending.preview.audio_files === 1 ? 'file' : 'files'}
            </li>
          )}
        </ul>
        <p>This cannot be undone. Export anything you want to keep first.</p>
      </ConfirmDialog>
    </div>
  )
}
