import { describe, expect, it } from 'vitest'

import {
  applyTheme,
  loadThemePreference,
  nextThemePreference,
  resolveTheme,
  saveThemePreference,
} from './theme'

describe('theme', () => {
  it('defaults to system and ignores junk in storage', () => {
    expect(loadThemePreference()).toBe('system')
    localStorage.setItem('stenivo.theme', 'neon')
    expect(loadThemePreference()).toBe('system')
  })

  it('round-trips a saved preference', () => {
    saveThemePreference('dark')
    expect(loadThemePreference()).toBe('dark')
  })

  it('resolves system against the OS setting', () => {
    expect(resolveTheme('system', true)).toBe('dark')
    expect(resolveTheme('system', false)).toBe('light')
    expect(resolveTheme('light', true)).toBe('light')
  })

  it('applies the dark class and color-scheme', () => {
    const root = document.createElement('html')
    applyTheme('dark', root)
    expect(root.classList.contains('dark')).toBe(true)
    expect(root.style.colorScheme).toBe('dark')
    applyTheme('light', root)
    expect(root.classList.contains('dark')).toBe(false)
  })

  it('cycles system → light → dark → system', () => {
    expect(nextThemePreference('system')).toBe('light')
    expect(nextThemePreference('light')).toBe('dark')
    expect(nextThemePreference('dark')).toBe('system')
  })
})
