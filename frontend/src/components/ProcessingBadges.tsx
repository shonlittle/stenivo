import { useQuery } from '@tanstack/react-query'
import { Cloud, HardDrive, Unplug } from 'lucide-react'

import { getAppInfo } from '../lib/api'

function Badge({ local, label }: { local: boolean; label: string }) {
  const Icon = local ? HardDrive : Cloud
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-border px-2 py-0.5 text-xs text-muted"
      title={local ? 'Processed on this Mac' : 'Sent to an external provider'}
    >
      <Icon aria-hidden className="size-3.5" />
      {label}: <strong className="font-medium text-text">{local ? 'Local' : 'External'}</strong>
    </span>
  )
}

/** Shows where meeting data is processed — a privacy requirement. */
export function ProcessingBadges() {
  const { data, isError, error } = useQuery({ queryKey: ['app-info'], queryFn: getAppInfo })

  if (isError) {
    return (
      <span role="alert" className="inline-flex items-center gap-1.5 text-xs text-recording">
        <Unplug aria-hidden className="size-3.5" />
        {error.message}
      </span>
    )
  }
  if (!data) return <span className="text-xs text-muted">Connecting…</span>

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Badge label="Transcription" local={data.processing.transcription_is_local} />
      <Badge label="AI notes" local={data.processing.llm_is_local} />
    </div>
  )
}
