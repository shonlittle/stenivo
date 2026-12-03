import { useEffect, useLayoutEffect, useRef, useState } from 'react'

export type SaveState = 'idle' | 'pending' | 'saving' | 'saved' | 'error'

/**
 * Debounced save of `value` via `save`. The first value is treated as
 * already saved. Pending edits are flushed when the component unmounts.
 */
export function useAutosave(value: string, save: (value: string) => Promise<unknown>, delay = 800) {
  const [state, setState] = useState<SaveState>('idle')
  const saved = useRef(value)
  const latest = useRef(value)
  const saveRef = useRef(save)
  useLayoutEffect(() => {
    saveRef.current = save
    latest.current = value
  })

  useEffect(() => {
    if (value === saved.current) return
    setState('pending')
    const timer = setTimeout(() => {
      setState('saving')
      saveRef
        .current(value)
        .then(() => {
          saved.current = value
          setState(latest.current === value ? 'saved' : 'pending')
        })
        .catch(() => setState('error'))
    }, delay)
    return () => clearTimeout(timer)
  }, [value, delay])

  useEffect(
    () => () => {
      if (latest.current !== saved.current) void saveRef.current(latest.current)
    },
    [],
  )

  return state
}
