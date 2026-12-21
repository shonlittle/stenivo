import { useQuery } from '@tanstack/react-query'
import { Check, Copy, Lock } from 'lucide-react'
import { useState } from 'react'

import { getMcpConfig } from '../lib/settings'
import type { UserSettings } from '../lib/types'

/**
 * Settings › Connections (M21, D60): let MCP apps such as Claude Desktop and
 * Claude Code read finished meetings. Off by default; transcripts need a
 * second switch. The server re-reads these on every call, so turning reading
 * off takes effect at once.
 */
export function ConnectionsSettings({
  values,
  locked,
  save,
  copy = (text) => navigator.clipboard.writeText(text),
}: {
  values: UserSettings
  locked: Set<string>
  save: (patch: Partial<UserSettings>) => Promise<unknown>
  /** Injected in tests; defaults to the clipboard. */
  copy?: (text: string) => Promise<void>
}) {
  const on = values.mcp_enabled
  const config = useQuery({ queryKey: ['mcp-config'], queryFn: getMcpConfig, enabled: on })

  return (
    <section
      id="connections"
      aria-labelledby="connections-heading"
      className="mt-6 rounded-lg border border-border bg-surface p-4"
    >
      <h2 id="connections-heading" className="text-base font-semibold">
        Connections
      </h2>
      <p className="mt-0.5 text-xs text-muted">
        Let Claude Desktop, Claude Code and other MCP apps search and read your meetings.
      </p>
      <div className="mt-4 space-y-3">
        <Switch
          label="Let Claude and other MCP apps read my meetings"
          hint="Finished meetings only: summaries, notes, action items and topics. Read-only: those apps can't change anything. What they read is sent to that app's AI provider."
          checked={on}
          disabled={locked.has('mcp_enabled')}
          locked={locked.has('mcp_enabled')}
          onChange={(checked) => void save({ mcp_enabled: checked }).catch(() => undefined)}
        />
        <div className={on ? '' : 'opacity-60'}>
          <Switch
            label="Include transcripts"
            hint="Every word said, with speakers and times. Summaries and notes are usually enough and share less."
            checked={values.mcp_transcripts}
            disabled={!on || locked.has('mcp_transcripts')}
            locked={locked.has('mcp_transcripts')}
            onChange={(checked) => void save({ mcp_transcripts: checked }).catch(() => undefined)}
          />
        </div>

        {on && config.data && (
          <div className="space-y-3 border-t border-border pt-3">
            <Snippet
              title="Claude Desktop"
              hint="Add this to claude_desktop_config.json (Settings › Developer › Edit Config), then restart Claude Desktop."
              text={config.data.claude_desktop}
              copy={copy}
            />
            <Snippet
              title="Claude Code"
              hint="Run this once in a terminal."
              text={config.data.claude_code}
              copy={copy}
            />
          </div>
        )}
        {on && config.isError && (
          <p role="alert" className="text-xs text-recording">
            Couldn't load the setup text: {config.error.message}
          </p>
        )}
      </div>
    </section>
  )
}

function Switch({
  label,
  hint,
  checked,
  disabled,
  locked,
  onChange,
}: {
  label: string
  hint: string
  checked: boolean
  disabled: boolean
  locked: boolean
  onChange: (checked: boolean) => void
}) {
  return (
    <label className="flex items-start gap-2 text-sm">
      <input
        type="checkbox"
        className="mt-0.5"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span>
        <span className="font-medium">{label}</span>
        {locked && <Lock aria-label="Set by the environment" className="ml-1 inline size-3.5" />}
        <span className="block text-xs text-muted">{hint}</span>
      </span>
    </label>
  )
}

function Snippet({
  title,
  hint,
  text,
  copy,
}: {
  title: string
  hint: string
  text: string
  copy: (text: string) => Promise<void>
}) {
  const [copied, setCopied] = useState(false)
  const onCopy = async () => {
    await copy(text)
    setCopied(true)
    window.setTimeout(() => setCopied(false), 2000)
  }
  return (
    <div>
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{title}</h3>
        <button
          type="button"
          aria-label={`Copy ${title} setup`}
          className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs hover:bg-accent-soft"
          onClick={() => void onCopy().catch(() => undefined)}
        >
          {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <p className="text-xs text-muted">{hint}</p>
      <pre className="mt-1 overflow-x-auto rounded-md bg-accent-soft p-2 text-xs">
        <code>{text}</code>
      </pre>
    </div>
  )
}
