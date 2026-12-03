import { useEffect, useState } from 'react'

import {
  applyTheme,
  loadThemePreference,
  resolveTheme,
  saveThemePreference,
  systemPrefersDark,
  type ThemePreference,
} from '../lib/theme'

export function useTheme() {
  const [preference, setPreference] = useState<ThemePreference>(loadThemePreference)

  useEffect(() => {
    saveThemePreference(preference)
    const update = () => applyTheme(resolveTheme(preference, systemPrefersDark()))
    update()
    if (preference !== 'system' || !window.matchMedia) return
    const query = window.matchMedia('(prefers-color-scheme: dark)')
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [preference])

  return { preference, setPreference }
}
