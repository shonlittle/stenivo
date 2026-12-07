import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { useState } from 'react'

import { getModelStatus, prepareModel } from '../lib/meetings'

const BUSY = new Set(['downloading', 'loading'])

/** Shows whether the local speech model is available and lets the user fetch it. */
export function ModelGate({ enabled }: { enabled: boolean }) {
  const client = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const { data } = useQuery({
    queryKey: ['model-status'],
    queryFn: getModelStatus,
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
          {data.state === 'downloading' ? 'Downloading' : 'Loading'} the speech model ({data.model}
          )…
        </p>
      ) : (
        <>
          <p>
            Transcription runs on this Mac and needs the <strong>{data.model}</strong> speech model
            (about 140 MB, downloaded once).
          </p>
          {(data.message || error) && (
            <p className="mt-1 text-recording">{error ?? data.message}</p>
          )}
          <button
            type="button"
            className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-on-accent"
            onClick={() => {
              setError(null)
              prepareModel()
                .then(() => client.invalidateQueries({ queryKey: ['model-status'] }))
                .catch((e: Error) => setError(e.message))
            }}
          >
            <Download aria-hidden className="size-4" /> Download speech model
          </button>
        </>
      )}
    </div>
  )
}
