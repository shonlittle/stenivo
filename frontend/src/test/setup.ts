import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

afterEach(() => {
  cleanup()
  document.head.querySelectorAll('meta[name="stenivo-token"]').forEach((m) => m.remove())
  localStorage.clear()
  document.documentElement.className = ''
})
