import { useQuery } from '@tanstack/react-query'
import { Lock, RefreshCw } from 'lucide-react'
import { useState } from 'react'

import { getOllamaModels } from '../lib/settings'
import type { LocalModel, UserSettings } from '../lib/types'

const field =
  'w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm disabled:opacity-60'

type ModelField = 'ollama_incremental_model' | 'ollama_final_model'

/**
 * Settings › AI notes › On this Mac (M22, D62–D64): the Ollama address (loopback
 * only, checked by the backend), its status, and the models it has pulled.
 * Stenivo never downloads a model or picks one for the user.
 */
export function LocalModelSettings({
  values,
  locked,
  save,
}: {
  values: UserSettings
  locked: Set<string>
  save: (patch: Partial<UserSettings>) => Promise<unknown>
}) {
  const models = useQuery({
    queryKey: ['ollama-models', values.ollama_url],
    queryFn: getOllamaModels,
    retry: false,
  })
  const data = models.data
  const names = data?.models ?? []

  return (
    <div className="space-y-4">
      <AddressInput
        value={values.ollama_url}
        locked={locked.has('ollama_url')}
        onSave={(url) => save({ ollama_url: url })}
      />

      <div role="status" className="flex items-start gap-2 text-xs">
        <span className="flex-1">
          {models.isPending && <span className="text-muted">Looking for Ollama…</span>}
          {models.isError && (
            <span className="text-recording">Couldn't check Ollama: {models.error.message}</span>
          )}
          {data && !data.reachable && (
            <span className="text-recording">
              {data.error ?? "Can't reach Ollama."}{' '}
              <a href="https://ollama.com" target="_blank" rel="noreferrer" className="underline">
                Get Ollama
              </a>
            </span>
          )}
          {data?.reachable && names.length === 0 && (
            <span className="text-muted">
              Ollama is running but has no models yet. Pull one in a terminal with{' '}
              <code>ollama pull</code>, then check again.
            </span>
          )}
          {data?.reachable && names.length > 0 && (
            <span className="text-muted">
              Ollama is running with {names.length === 1 ? '1 model' : `${names.length} models`}.
            </span>
          )}
        </span>
        <button
          type="button"
          className="inline-flex items-center gap-1 rounded border border-border px-2 py-0.5 disabled:opacity-60"
          onClick={() => void models.refetch()}
          disabled={models.isFetching}
        >
          <RefreshCw aria-hidden className="size-3" /> Check again
        </button>
      </div>

      <div className="grid gap-4 sm:grid-cols-2">
        <ModelPicker
          name="ollama_incremental_model"
          label="Model during the meeting"
          empty="Choose a model"
          models={names}
          values={values}
          locked={locked}
          save={save}
        />
        <ModelPicker
          name="ollama_final_model"
          label="Model for the summary, chat and drafts"
          empty="Same as during the meeting"
          models={names}
          values={values}
          locked={locked}
          save={save}
        />
      </div>
      <p className="text-xs text-muted">
        Everything stays on this Mac: Stenivo sends meeting text only to Ollama at this address.
        Local models are slower and less accurate than Claude. If Ollama isn't running, notes wait
        and nothing is sent to the cloud.
      </p>
    </div>
  )
}

function AddressInput({
  value,
  locked,
  onSave,
}: {
  value: string
  locked: boolean
  onSave: (url: string) => Promise<unknown>
}) {
  const [draft, setDraft] = useState(value)
  const [seen, setSeen] = useState(value)
  if (value !== seen) {
    // Saved elsewhere (or normalised by the backend): show what is stored.
    setSeen(value)
    setDraft(value)
  }
  const commit = () => {
    const next = draft.trim()
    if (next && next !== value) void onSave(next).catch(() => setDraft(value))
  }
  return (
    <label className="block space-y-1.5">
      <span className="flex items-center gap-1.5 text-sm font-medium">
        Ollama address
        {locked && <LockedTag />}
      </span>
      <input
        className={field}
        value={draft}
        disabled={locked}
        spellCheck={false}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') commit()
        }}
      />
      <span className="block text-xs text-muted">
        On this Mac only (127.0.0.1 or localhost). Ollama's default is http://127.0.0.1:11434.
      </span>
    </label>
  )
}

function ModelPicker({
  name,
  label,
  empty,
  models,
  values,
  locked,
  save,
}: {
  name: ModelField
  label: string
  empty: string
  models: LocalModel[]
  values: UserSettings
  locked: Set<string>
  save: (patch: Partial<UserSettings>) => Promise<unknown>
}) {
  const current = values[name]
  const missing = current !== '' && !models.some((m) => m.name === current)
  return (
    <label className="block space-y-1.5">
      <span className="flex items-center gap-1.5 text-sm font-medium">
        {label}
        {locked.has(name) && <LockedTag />}
      </span>
      <select
        className={field}
        value={current}
        disabled={locked.has(name)}
        onChange={(e) => void save({ [name]: e.target.value })}
      >
        <option value="">{empty}</option>
        {missing && <option value={current}>{current} (not in Ollama)</option>}
        {models.map((m) => (
          <option key={m.name} value={m.name}>
            {m.parameter_size ? `${m.name} — ${m.parameter_size}` : m.name}
          </option>
        ))}
      </select>
    </label>
  )
}

function LockedTag() {
  return (
    <span className="inline-flex items-center gap-1 text-xs font-normal text-muted">
      <Lock aria-hidden className="size-3" /> Set by the environment
    </span>
  )
}
