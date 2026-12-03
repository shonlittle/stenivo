import { useEffect, useState } from 'react'

export function useMediaQuery(query: string): boolean {
  const get = () => window.matchMedia?.(query).matches ?? false
  const [matches, setMatches] = useState(get)
  useEffect(() => {
    if (!window.matchMedia) return
    const list = window.matchMedia(query)
    const update = () => setMatches(list.matches)
    update()
    list.addEventListener('change', update)
    return () => list.removeEventListener('change', update)
  }, [query])
  return matches
}
