import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

import { resetThemeStore } from '../hooks/useTheme'

afterEach(() => {
  cleanup()
  document.head.querySelectorAll('meta[name="stenivo-token"]').forEach((m) => m.remove())
  localStorage.clear()
  resetThemeStore()
  document.documentElement.className = ''
})
