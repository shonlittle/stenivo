import { Monitor, Moon, Sun } from 'lucide-react'

import { useTheme } from '../hooks/useTheme'
import { nextThemePreference } from '../lib/theme'

const ICONS = { system: Monitor, light: Sun, dark: Moon } as const
const LABELS = { system: 'System theme', light: 'Light theme', dark: 'Dark theme' } as const

export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const { preference, setPreference } = useTheme()
  const Icon = ICONS[preference]
  return (
    <button
      type="button"
      onClick={() => setPreference(nextThemePreference(preference))}
      className="inline-flex items-center gap-2 rounded-md px-2 py-1.5 text-xs text-muted hover:bg-accent-soft hover:text-text"
      aria-label={`${LABELS[preference]} (click to change)`}
      title={compact ? LABELS[preference] : undefined}
    >
      <Icon aria-hidden className="size-4" />
      {!compact && LABELS[preference]}
    </button>
  )
}
