/**
 * The native desktop window (pywebview), when Stenivo runs as an app rather
 * than in a browser tab. pywebview injects ``window.pywebview.api`` and then
 * fires ``pywebviewready``; in a browser neither exists and these do nothing.
 */

export interface DesktopApi {
  set_on_top: (onTop: boolean) => Promise<boolean>
  set_title: (title: string) => Promise<void>
}

declare global {
  interface Window {
    pywebview?: { api: DesktopApi }
  }
}

export function desktopApi(): DesktopApi | null {
  return window.pywebview?.api ?? null
}

/** Calls ``ready`` once the desktop bridge exists (now, or when it arrives). */
export function onDesktopReady(ready: (api: DesktopApi) => void): () => void {
  const api = desktopApi()
  if (api) {
    ready(api)
    return () => undefined
  }
  const listener = () => {
    const late = desktopApi()
    if (late) ready(late)
  }
  window.addEventListener('pywebviewready', listener, { once: true })
  return () => window.removeEventListener('pywebviewready', listener)
}

const ON_TOP_KEY = 'stenivo.onTop'

export function loadOnTop(): boolean {
  return localStorage.getItem(ON_TOP_KEY) === 'true'
}

export function saveOnTop(onTop: boolean): void {
  localStorage.setItem(ON_TOP_KEY, String(onTop))
}
