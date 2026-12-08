import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { useState } from 'react'

import {
  getModelStatus,
  getVoiceModelStatus,
  prepareModel,
  prepareVoiceModel,
} from '../lib/meetings'

const BUSY = new Set(['downloading', 'loading'])

const SPEECH_SIZES: Record<string, string> = {
  tiny: 'about 75 MB',
  base: 'about 140 MB',
  small: 'about 460 MB',
  medium: 'about 1.5 GB',
  'large-v3': 'about 3 GB',
}

const KINDS = {
  speech: {
    queryKey: 'model-status',
    status: getModelStatus,
    prepare: prepareModel,
    name: 'speech model',
    why: 'Transcription runs on this Mac and needs the',
    size: (model: string) => SPEECH_SIZES[model] ?? 'downloaded once',
  },
  voices: {
    queryKey: 'voice-model-status',
    status: getVoiceModelStatus,
    prepare: prepareVoiceModel,
    name: 'voice model',
    why: 'Telling people apart in the room runs on this Mac and needs the',
    size: () => 'about 30 MB',
  },
} as const

interface Props {
  enabled: boolean
  /** speech: Whisper, for any transcript; voices: tells in-person speakers apart. */
  kind?: keyof typeof KINDS
}

/** Shows whether a local model is available and lets the user fetch it. */
export function ModelGate({ enabled, kind = 'speech' }: Props) {
  const client = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const config = KINDS[kind]
  const { data } = useQuery({
    queryKey: [config.queryKey],
    queryFn: config.status,
    enabled,
    refetchInterval: (query) =>
      query.state.data && BUSY.has(query.state.data.state) ? 1000 : false,
  })
  if (!enabled || !data || data.state === 'ready' || data.state === 'downloaded') return null

  const busy = BUSY.has(data.state)
  return (
    <div className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm" role="status">
      {busy ? (
        <p>
          {data.state === 'downloading' ? 'Downloading' : 'Loading'} the {config.name} ({data.model}
          )…
        </p>
      ) : (
        <>
          <p>
            {config.why} <strong>{data.model}</strong> {config.name} ({config.size(data.model)},
            downloaded once).
          </p>
          {(data.message || error) && (
            <p className="mt-1 text-recording">{error ?? data.message}</p>
          )}
          <button
            type="button"
            className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-on-accent"
            onClick={() => {
              setError(null)
              config
                .prepare()
                .then(() => client.invalidateQueries({ queryKey: [config.queryKey] }))
                .catch((e: Error) => setError(e.message))
            }}
          >
            <Download aria-hidden className="size-4" /> Download {config.name}
          </button>
        </>
      )}
    </div>
  )
}
