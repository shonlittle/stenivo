import { useEffect, useState } from 'react'

import { type DesktopApi, loadOnTop, onDesktopReady, saveOnTop } from '../lib/desktop'

/**
 * Desktop window features: mirrors ``document.title`` (the ● REC indicator)
 * into the window title and offers "keep on top". ``api`` is null in a browser.
 */
export function useDesktop() {
  const [api, setApi] = useState<DesktopApi | null>(null)
  const [onTop, setOnTopState] = useState(loadOnTop)

  useEffect(() => onDesktopReady(setApi), [])

  useEffect(() => {
    if (!api) return
    void api.set_on_top(onTop)
  }, [api, onTop])

  useEffect(() => {
    if (!api) return
    const mirror = () => void api.set_title(document.title)
    mirror()
    const title = document.querySelector('title')
    if (!title) return
    const observer = new MutationObserver(mirror)
    observer.observe(title, { childList: true, characterData: true, subtree: true })
    return () => observer.disconnect()
  }, [api])

  const setOnTop = (value: boolean) => {
    saveOnTop(value)
    setOnTopState(value)
  }

  return { desktop: api !== null, onTop, setOnTop }
}
