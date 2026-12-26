import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Lock, Monitor, Moon, RefreshCw, Sun } from 'lucide-react'
import { useEffect, useState } from 'react'

import { ApiKeyField } from '../components/ApiKeyField'
import { CalendarSettings } from '../components/CalendarSettings'
import { ConnectionsSettings } from '../components/ConnectionsSettings'
import { LocalModelSettings } from '../components/LocalModelSettings'
import { ModelGate } from '../components/ModelGate'
import { RetentionSettings } from '../components/RetentionSettings'
import { TermsField } from '../components/TermsField'
import { useTheme } from '../hooks/useTheme'
import { getDevices } from '../lib/meetings'
import { getSettings, getTemplates, patchSettings } from '../lib/settings'
import type { ThemePreference } from '../lib/theme'
import type { UserSettings } from '../lib/types'

const field =
  'w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm disabled:opacity-60'

const CLAUDE_MODELS: [string, string][] = [
  ['claude-opus-5-5', 'Claude Opus 5.5 — best notes'],
  ['claude-sonnet-5-5', 'Claude Sonnet 5.5 — faster, lower cost'],
  ['claude-haiku-5-5', 'Claude Haiku 5.5 — fastest, lowest cost'],
]

const WHISPER_MODELS: [UserSettings['whisper_model'], string][] = [
  ['tiny', 'Tiny — fastest, about 75 MB'],
  ['base', 'Base — faster, less accurate, about 140 MB'],
  ['small', 'Small — recommended, about 460 MB'],
  ['medium', 'Medium — slow on older Macs, about 1.5 GB'],
  ['large-v3', 'Large v3 — most accurate, about 3 GB'],
]

const THEMES: [ThemePreference, string, typeof Sun][] = [
  ['system', 'System', Monitor],
  ['light', 'Light', Sun],
  ['dark', 'Dark', Moon],
]

const RESTART_FIELDS = new Set<keyof UserSettings>([
  'mic_device_name',
  'system_device_name',
  'system_device_hint',
  'echo_gate_seconds',
  'stt_provider',
  'whisper_model',
  'voice_separation',
  'terms',
  'end_detection',
  'end_silence_minutes',
  'end_countdown_minutes',
])

const SILENCE_MINUTES: UserSettings['end_silence_minutes'][] = [5, 10, 15, 30]
const COUNTDOWN_MINUTES: UserSettings['end_countdown_minutes'][] = [1, 2, 5]

export function SettingsPage() {
  const client = useQueryClient()
  const settings = useQuery({ queryKey: ['settings'], queryFn: getSettings })
  const [saved, setSaved] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!saved) return
    const timer = setTimeout(() => setSaved(null), 2500)
    return () => clearTimeout(timer)
  }, [saved])

  if (settings.isError) {
    return (
      <p role="alert" className="text-recording">
        {settings.error.message}
      </p>
    )
  }
  if (!settings.data) return <p className="text-muted">Loading…</p>

  const { values } = settings.data
  const locked = new Set<string>(settings.data.locked)

  const save = async (patch: Partial<UserSettings>) => {
    setError(null)
    try {
      client.setQueryData(['settings'], await patchSettings(patch))
      await client.invalidateQueries({ queryKey: ['app-info'] })
      if ('whisper_model' in patch || 'stt_provider' in patch) {
        await client.invalidateQueries({ queryKey: ['model-status'] })
      }
      const keys = Object.keys(patch) as (keyof UserSettings)[]
      setSaved(
        keys.some((k) => RESTART_FIELDS.has(k)) ? 'Saved — applies to the next recording' : 'Saved',
      )
    } catch (e) {
      setError((e as Error).message)
      throw e
    }
  }
  const quietSave = (patch: Partial<UserSettings>) => save(patch).catch(() => undefined)
  const props = { values, locked, save: quietSave }

  return (
    <section className="mx-auto max-w-2xl pb-10">
      <div className="sticky -top-6 z-10 -mx-2 flex items-baseline gap-3 bg-bg px-2 pt-1 pb-2">
        <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
        {saved && (
          <span role="status" className="text-xs text-muted">
            {saved}
          </span>
        )}
        {error && (
          <span role="alert" className="text-xs text-recording">
            {error}
          </span>
        )}
      </div>

      <Section title="Audio" description="Devices are chosen per meeting; these are the defaults.">
        <Devices {...props} />
        <Field label="Echo gate (seconds)" name="echo_gate_seconds" locked={locked}>
          <NumberInput
            value={values.echo_gate_seconds}
            min={0}
            max={5}
            step={0.1}
            disabled={locked.has('echo_gate_seconds')}
            onSave={(v) => quietSave({ echo_gate_seconds: v })}
          />
          <Hint>
            Ignores your microphone briefly after the call audio speaks, so speaker echo isn't
            transcribed twice.
          </Hint>
        </Field>
      </Section>

      <Section title="Transcription">
        <Field label="Provider" name="stt_provider" locked={locked}>
          <select
            className={field}
            value={values.stt_provider}
            disabled={locked.has('stt_provider')}
            onChange={(e) =>
              void quietSave({ stt_provider: e.target.value as UserSettings['stt_provider'] })
            }
          >
            <option value="local">On this Mac (Whisper)</option>
            <option value="cloud" disabled>
              Cloud — not available yet
            </option>
            {values.stt_provider === 'fake' && <option value="fake">Demo (synthetic text)</option>}
          </select>
        </Field>
        {values.stt_provider === 'local' && (
          <>
            <Field label="Speech model" name="whisper_model" locked={locked}>
              <select
                className={field}
                value={values.whisper_model}
                disabled={locked.has('whisper_model')}
                onChange={(e) =>
                  void quietSave({
                    whisper_model: e.target.value as UserSettings['whisper_model'],
                  })
                }
              >
                {WHISPER_MODELS.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <ModelGate enabled />
          </>
        )}
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={values.voice_separation}
            disabled={locked.has('voice_separation')}
            onChange={(e) => void quietSave({ voice_separation: e.target.checked })}
          />
          <span>
            <span className="font-medium">Tell voices apart in person</span>
            <span className="block text-xs text-muted">
              In-person meetings label each voice Speaker 1, Speaker 2, … using a small voice model
              on this Mac. Voiceprints are kept only while recording and never saved.
            </span>
          </span>
        </label>
        <ModelGate kind="voices" enabled={values.voice_separation} />
        <TermsField
          terms={values.terms}
          locked={locked.has('terms')}
          onSave={(terms) => quietSave({ terms })}
        />
      </Section>

      <Section
        title="Meeting end"
        description="For when a recording is left running after the meeting."
      >
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={values.end_detection}
            disabled={locked.has('end_detection')}
            onChange={(e) => void quietSave({ end_detection: e.target.checked })}
          />
          <span>
            <span className="font-medium">Stop recording when a meeting seems over</span>
            <span className="block text-xs text-muted">
              After goodbyes and a minute of quiet, or a long silence, Stenivo asks whether the
              meeting has ended. If nobody answers, it stops the recording and writes the summary.
            </span>
          </span>
        </label>
        {values.end_detection && (
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Ask after this much silence" name="end_silence_minutes" locked={locked}>
              <select
                className={field}
                value={values.end_silence_minutes}
                disabled={locked.has('end_silence_minutes')}
                onChange={(e) =>
                  void quietSave({
                    end_silence_minutes: Number(
                      e.target.value,
                    ) as UserSettings['end_silence_minutes'],
                  })
                }
              >
                {SILENCE_MINUTES.map((m) => (
                  <option key={m} value={m}>
                    {m} minutes
                  </option>
                ))}
              </select>
            </Field>
            <Field
              label="Stop if nobody answers within"
              name="end_countdown_minutes"
              locked={locked}
            >
              <select
                className={field}
                value={values.end_countdown_minutes}
                disabled={locked.has('end_countdown_minutes')}
                onChange={(e) =>
                  void quietSave({
                    end_countdown_minutes: Number(
                      e.target.value,
                    ) as UserSettings['end_countdown_minutes'],
                  })
                }
              >
                {COUNTDOWN_MINUTES.map((m) => (
                  <option key={m} value={m}>
                    {m === 1 ? '1 minute' : `${m} minutes`}
                  </option>
                ))}
              </select>
            </Field>
          </div>
        )}
      </Section>

      <Section
        title="AI notes"
        description={
          values.llm_provider === 'anthropic'
            ? 'The transcript is sent to the AI provider to write notes and the summary.'
            : 'Notes and the summary are written on this Mac; the transcript stays here.'
        }
      >
        <Field label="Provider" name="llm_provider" locked={locked}>
          <select
            className={field}
            value={values.llm_provider}
            disabled={locked.has('llm_provider')}
            onChange={(e) =>
              void quietSave({ llm_provider: e.target.value as UserSettings['llm_provider'] })
            }
          >
            <option value="anthropic">Anthropic Claude</option>
            <option value="ollama">On this Mac (Ollama)</option>
            <option value="fake">Demo notes — nothing leaves this Mac</option>
          </select>
        </Field>
        {values.llm_provider === 'anthropic' && (
          <>
            <ApiKeyField provider="anthropic" label="Anthropic API key" />
            <div className="grid gap-4 sm:grid-cols-2">
              <ModelSelect name="incremental_model" label="Model during the meeting" {...props} />
              <ModelSelect name="final_model" label="Model for the final summary" {...props} />
            </div>
          </>
        )}
        {values.llm_provider === 'ollama' && <LocalModelSettings {...props} />}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Update notes every (seconds)" name="notes_interval_seconds" locked={locked}>
            <NumberInput
              value={values.notes_interval_seconds}
              min={15}
              max={3600}
              step={15}
              disabled={locked.has('notes_interval_seconds')}
              onSave={(v) => quietSave({ notes_interval_seconds: v })}
            />
          </Field>
          <Field label="…once this many new words" name="notes_min_new_words" locked={locked}>
            <NumberInput
              value={values.notes_min_new_words}
              min={0}
              max={10000}
              step={10}
              integer
              disabled={locked.has('notes_min_new_words')}
              onSave={(v) => quietSave({ notes_min_new_words: v })}
            />
          </Field>
        </div>
        <Hint>More frequent updates cost more tokens; the final summary is unaffected.</Hint>
        <DefaultTemplate {...props} />
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-0.5"
            checked={values.find_topics}
            disabled={locked.has('find_topics')}
            onChange={(e) => void quietSave({ find_topics: e.target.checked })}
          />
          <span>
            <span className="font-medium">Find topics after each meeting</span>
            <span className="block text-xs text-muted">
              One small AI call per meeting labels it with its main topics, from its summary and
              notes, so you can follow a subject across meetings on the Topics page.
            </span>
          </span>
        </label>
      </Section>

      <CalendarSettings {...props} />

      <ConnectionsSettings {...props} />

      <Section title="Retention" description="Everything is stored only on this Mac.">
        <RetentionSettings values={values} locked={locked} save={save} field={field} />
      </Section>

      <Section title="Appearance">
        <ThemeChoice />
      </Section>
    </section>
  )
}

interface FieldProps {
  values: UserSettings
  locked: ReadonlySet<string>
  save: (patch: Partial<UserSettings>) => Promise<unknown>
}

function Section({
  title,
  description,
  children,
}: {
  title: string
  description?: string
  children: React.ReactNode
}) {
  return (
    <section className="mt-6 rounded-lg border border-border bg-surface p-4">
      <h2 className="text-base font-semibold">{title}</h2>
      {description && <p className="mt-0.5 text-xs text-muted">{description}</p>}
      <div className="mt-4 space-y-4">{children}</div>
    </section>
  )
}

function Field({
  label,
  name,
  locked,
  children,
}: {
  label: string
  name: keyof UserSettings
  locked: ReadonlySet<string>
  children: React.ReactNode
}) {
  return (
    <label className="block space-y-1.5">
      <span className="flex items-center gap-1.5 text-sm font-medium">
        {label}
        {locked.has(name) && (
          <span className="inline-flex items-center gap-1 text-xs font-normal text-muted">
            <Lock aria-hidden className="size-3" /> Set by the environment
          </span>
        )}
      </span>
      {children}
    </label>
  )
}

function Hint({ children }: { children: React.ReactNode }) {
  return <span className="block text-xs text-muted">{children}</span>
}

/** Saves on blur or Enter, only when the value is valid and changed. */
function NumberInput({
  value,
  min,
  max,
  step,
  integer = false,
  disabled,
  onSave,
}: {
  value: number
  min: number
  max: number
  step: number
  integer?: boolean
  disabled: boolean
  onSave: (value: number) => Promise<unknown>
}) {
  const [text, setText] = useState(String(value))
  const [shown, setShown] = useState(value)
  if (shown !== value) {
    // Saved elsewhere (or reset): show the new value.
    setShown(value)
    setText(String(value))
  }
  const parsed = Number(text)
  const valid =
    text.trim() !== '' &&
    Number.isFinite(parsed) &&
    parsed >= min &&
    parsed <= max &&
    (!integer || Number.isInteger(parsed))

  const commit = () => {
    if (!valid) setText(String(value))
    else if (parsed !== value) void onSave(parsed)
  }
  return (
    <input
      type="number"
      inputMode="decimal"
      className={field}
      value={text}
      min={min}
      max={max}
      step={step}
      disabled={disabled}
      aria-invalid={!valid}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') e.currentTarget.blur()
      }}
    />
  )
}

function Devices({ values, locked, save }: FieldProps) {
  const [refresh, setRefresh] = useState(0)
  const devices = useQuery({
    queryKey: ['devices', refresh],
    queryFn: () => getDevices(refresh > 0),
  })
  const tap = devices.data?.system_tap ?? null
  const names = devices.data?.devices.map((d) => d.name) ?? []
  const options = (current: string | null) =>
    current && !names.includes(current) ? [...names, current] : names
  const systemNames = tap ? [tap, ...names] : names
  const systemOptions = (current: string | null) =>
    current && !systemNames.includes(current) ? [...systemNames, current] : systemNames

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Microphone" name="mic_device_name" locked={locked}>
          <select
            className={field}
            value={values.mic_device_name ?? ''}
            disabled={locked.has('mic_device_name')}
            onChange={(e) => void save({ mic_device_name: e.target.value || null })}
          >
            <option value="">System default</option>
            {options(values.mic_device_name).map((name) => (
              <option key={name} value={name}>
                {name}
                {names.includes(name) ? '' : ' (not connected)'}
              </option>
            ))}
          </select>
        </Field>
        <Field label="System audio" name="system_device_name" locked={locked}>
          <select
            className={field}
            value={values.system_device_name ?? ''}
            disabled={locked.has('system_device_name')}
            onChange={(e) => void save({ system_device_name: e.target.value || null })}
          >
            <option value="">Detect automatically</option>
            {systemOptions(values.system_device_name).map((name) => (
              <option key={name} value={name}>
                {name}
                {name === tap
                  ? ' — no BlackHole needed'
                  : systemNames.includes(name)
                    ? ''
                    : ' (not connected)'}
              </option>
            ))}
          </select>
        </Field>
      </div>
      <div className="flex items-center justify-between text-xs text-muted">
        <span>
          {devices.isError
            ? `Could not list devices: ${devices.error.message}`
            : tap
              ? `Call audio is recorded from ${tap}; macOS asks once for permission.`
              : devices.data?.suggested_system
                ? `Detected system audio: ${devices.data.suggested_system}`
                : 'No system-audio device found — needs macOS 14.4 or later, or BlackHole (see the README).'}
        </span>
        <button
          type="button"
          onClick={() => setRefresh((n) => n + 1)}
          className="inline-flex items-center gap-1 hover:text-text"
        >
          <RefreshCw aria-hidden className="size-3.5" /> Refresh devices
        </button>
      </div>
    </>
  )
}

function ModelSelect({
  name,
  label,
  values,
  locked,
  save,
}: FieldProps & { name: 'incremental_model' | 'final_model'; label: string }) {
  const current = values[name]
  const options = CLAUDE_MODELS.some(([id]) => id === current)
    ? CLAUDE_MODELS
    : [...CLAUDE_MODELS, [current, current] as [string, string]]
  return (
    <Field label={label} name={name} locked={locked}>
      <select
        className={field}
        value={current}
        disabled={locked.has(name)}
        onChange={(e) => void save({ [name]: e.target.value })}
      >
        {options.map(([id, text]) => (
          <option key={id} value={id}>
            {text}
          </option>
        ))}
      </select>
    </Field>
  )
}

function DefaultTemplate({ values, locked, save }: FieldProps) {
  const templates = useQuery({ queryKey: ['templates'], queryFn: getTemplates })
  return (
    <Field
      label="Default template (General and Custom meetings)"
      name="default_template_id"
      locked={locked}
    >
      <select
        className={field}
        value={values.default_template_id}
        disabled={locked.has('default_template_id')}
        onChange={(e) => void save({ default_template_id: e.target.value })}
      >
        {(templates.data ?? []).map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
          </option>
        ))}
        {!templates.data && <option value={values.default_template_id}>Loading…</option>}
      </select>
    </Field>
  )
}

function ThemeChoice() {
  const { preference, setPreference } = useTheme()
  return (
    <div role="radiogroup" aria-label="Theme" className="flex gap-2">
      {THEMES.map(([value, label, Icon]) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={preference === value}
          onClick={() => setPreference(value)}
          className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-sm ${
            preference === value ? 'border-accent bg-accent-soft' : 'border-border'
          }`}
        >
          <Icon aria-hidden className="size-4" />
          {label}
        </button>
      ))}
    </div>
  )
}
