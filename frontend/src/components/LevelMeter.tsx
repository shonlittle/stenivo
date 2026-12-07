import { Mic, MonitorSpeaker } from 'lucide-react'

import type { SourceLive } from '../lib/live'
import type { SourceName } from '../lib/types'

const LABELS: Record<SourceName, string> = { mic: 'Microphone', system: 'System audio' }

function dotClass(state: string | null): string {
  switch (state) {
    case 'active':
      return 'bg-success'
    case 'paused':
      return 'bg-warning'
    case 'lost':
      return 'bg-recording animate-pulse motion-reduce:animate-none'
    default:
      return 'bg-muted'
  }
}

export function LevelMeter({ name, live }: { name: SourceName; live: SourceLive | undefined }) {
  const Icon = name === 'mic' ? Mic : MonitorSpeaker
  const level = live?.state === 'active' ? (live.level ?? 0) : 0
  const peak = live?.state === 'active' ? (live.peak ?? 0) : 0
  const state = live?.state ?? null
  return (
    <div
      className="flex min-w-0 items-center gap-2"
      title={`${LABELS[name]}: ${live?.device ?? 'no device'} (${state ?? 'idle'})`}
    >
      <span aria-hidden className={`size-2 shrink-0 rounded-full ${dotClass(state)}`} />
      <Icon aria-hidden className="size-4 shrink-0 text-muted" />
      <div
        role="meter"
        aria-label={`${LABELS[name]} level`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(level * 100)}
        className="relative h-1.5 w-20 overflow-hidden rounded-full bg-border"
      >
        <div
          className="absolute inset-y-0 left-0 rounded-full bg-accent transition-[width] duration-100"
          style={{ width: `${level * 100}%` }}
        />
        <div className="absolute inset-y-0 w-0.5 bg-text/60" style={{ left: `${peak * 100}%` }} />
      </div>
      <span className="sr-only">{state}</span>
    </div>
  )
}
