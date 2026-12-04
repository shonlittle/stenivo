import { useEffect, useSyncExternalStore } from 'react'

import {
  applyTheme,
  loadThemePreference,
  resolveTheme,
  saveThemePreference,
  systemPrefersDark,
  type ThemePreference,
} from '../lib/theme'

// One preference for the whole app, so the sidebar toggle and Settings agree.
let current: ThemePreference | null = null
const listeners = new Set<() => void>()

function getPreference(): ThemePreference {
  current ??= loadThemePreference()
  return current
}

function setPreference(preference: ThemePreference) {
  current = preference
  saveThemePreference(preference)
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** Test seam: forget the cached preference (localStorage is re-read). */
export function resetThemeStore() {
  current = null
}

export function useTheme() {
  const preference = useSyncExternalStore(subscribe, getPreference)

  useEffect(() => {
    const update = () => applyTheme(resolveTheme(preference, systemPrefersDark()))
    update()
    if (preference !== 'system' || !window.matchMedia) return
    const query = window.matchMedia('(prefers-color-scheme: dark)')
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [preference])

  return { preference, setPreference }
}
