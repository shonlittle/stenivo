export type ThemePreference = 'system' | 'light' | 'dark'

const STORAGE_KEY = 'stenivo.theme'
const PREFERENCES: readonly ThemePreference[] = ['system', 'light', 'dark']

export function loadThemePreference(): ThemePreference {
  const stored = localStorage.getItem(STORAGE_KEY)
  return PREFERENCES.includes(stored as ThemePreference) ? (stored as ThemePreference) : 'system'
}

export function saveThemePreference(preference: ThemePreference): void {
  localStorage.setItem(STORAGE_KEY, preference)
}

export function systemPrefersDark(): boolean {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false
}

export function resolveTheme(preference: ThemePreference, prefersDark: boolean): 'light' | 'dark' {
  if (preference === 'system') return prefersDark ? 'dark' : 'light'
  return preference
}

export function applyTheme(theme: 'light' | 'dark', root: HTMLElement = document.documentElement) {
  root.classList.toggle('dark', theme === 'dark')
  root.style.colorScheme = theme
}

export function nextThemePreference(current: ThemePreference): ThemePreference {
  return PREFERENCES[(PREFERENCES.indexOf(current) + 1) % PREFERENCES.length] ?? 'system'
}
