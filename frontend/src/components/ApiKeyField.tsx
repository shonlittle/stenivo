import { useQuery, useQueryClient } from '@tanstack/react-query'
import { KeyRound } from 'lucide-react'
import { type FormEvent, useState } from 'react'

import { getCredentials, removeCredential, saveCredential } from '../lib/settings'

interface Props {
  provider: string
  label: string
}

/**
 * Write-only API key: saved to the macOS Keychain by the backend and never
 * shown again — the app only learns whether one is configured.
 */
export function ApiKeyField({ provider, label }: Props) {
  const client = useQueryClient()
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ tone: 'ok' | 'error'; text: string } | null>(null)
  const credentials = useQuery({ queryKey: ['credentials'], queryFn: getCredentials })
  const status = credentials.data?.find((c) => c.provider === provider)

  const run = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true)
    setMessage(null)
    try {
      await work()
      setKey('')
      setMessage({ tone: 'ok', text: done })
      await client.invalidateQueries({ queryKey: ['credentials'] })
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (key.trim()) void run(() => saveCredential(provider, key.trim()), 'Key saved to Keychain')
  }

  const fromEnv = status?.source === 'environment'
  return (
    <form onSubmit={submit} className="space-y-1.5">
      <span className="flex items-center gap-2 text-sm font-medium">
        <KeyRound aria-hidden className="size-4 text-muted" />
        {label}
        <span className="text-xs font-normal text-muted" role="status">
          {status === undefined
            ? ''
            : status.configured
              ? fromEnv
                ? 'Set by the environment'
                : 'Saved in Keychain'
              : 'Not set'}
        </span>
      </span>
      {fromEnv ? (
        <p className="text-xs text-muted">
          The key comes from an environment variable, which takes precedence. Remove it there to
          manage the key here.
        </p>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="password"
            aria-label={label}
            autoComplete="off"
            spellCheck={false}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder={status?.configured ? 'Enter a new key to replace it' : 'Paste your key'}
            className="min-w-60 flex-1 rounded-md border border-border bg-surface px-3 py-1.5 text-sm"
          />
          <button
            type="submit"
            disabled={busy || key.trim().length < 8}
            className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-on-accent disabled:opacity-40"
          >
            Save key
          </button>
          {status?.configured && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void run(() => removeCredential(provider), 'Key removed')}
              className="rounded-md border border-border px-3 py-1.5 text-sm"
            >
              Remove
            </button>
          )}
        </div>
      )}
      {message && (
        <p
          role={message.tone === 'error' ? 'alert' : 'status'}
          className={`text-xs ${message.tone === 'error' ? 'text-recording' : 'text-muted'}`}
        >
          {message.text}
        </p>
      )}
    </form>
  )
}
