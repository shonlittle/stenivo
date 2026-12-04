import { Check, ChevronDown, Download } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { getExport, getSummaryMarkdown } from '../lib/meetings'
import type { ExportFormat } from '../lib/types'

const FORMATS: [ExportFormat, string][] = [
  ['md', 'Markdown (.md)'],
  ['txt', 'Plain text (.txt)'],
  ['json', 'JSON (.json)'],
]

interface Props {
  meetingId: string
  /** Injected in tests; defaults to a browser download / the clipboard. */
  save?: (filename: string, blob: Blob) => void
  copy?: (text: string) => Promise<void>
}

function saveFile(filename: string, blob: Blob) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const copyText = (text: string) => navigator.clipboard.writeText(text)

/** Download the meeting (Markdown, text, JSON) or copy its summary. */
export function ExportMenu({ meetingId, save = saveFile, copy = copyText }: Props) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const root = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])

  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setDone(null), 2500)
    return () => clearTimeout(timer)
  }, [done])

  const act = async (work: () => Promise<string>) => {
    setOpen(false)
    setBusy(true)
    setError(null)
    try {
      setDone(await work())
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const download = (format: ExportFormat) =>
    act(async () => {
      const file = await getExport(meetingId, format)
      save(file.filename, file.blob)
      return 'Exported'
    })

  const copySummary = () =>
    act(async () => {
      await copy(await getSummaryMarkdown(meetingId))
      return 'Summary copied'
    })

  return (
    <div
      ref={root}
      className="relative flex items-center gap-2"
      onKeyDown={(e) => {
        if (e.key === 'Escape') setOpen(false)
      }}
    >
      {done && (
        <span role="status" className="inline-flex items-center gap-1 text-xs text-muted">
          <Check aria-hidden className="size-3.5" />
          {done}
        </span>
      )}
      {error && (
        <span role="alert" className="text-xs text-recording">
          {error}
        </span>
      )}
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={busy}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface px-3 py-1.5 text-sm font-medium disabled:opacity-50"
      >
        <Download aria-hidden className="size-4" />
        Export
        <ChevronDown aria-hidden className="size-3.5" />
      </button>
      {open && (
        <div
          role="menu"
          aria-label="Export"
          className="absolute top-full right-0 z-10 mt-1 w-48 rounded-md border border-border bg-surface py-1 text-sm shadow-lg"
        >
          {FORMATS.map(([format, label]) => (
            <button
              key={format}
              type="button"
              role="menuitem"
              onClick={() => void download(format)}
              className="block w-full px-3 py-1.5 text-left hover:bg-bg"
            >
              {label}
            </button>
          ))}
          <div className="my-1 border-t border-border" />
          <button
            type="button"
            role="menuitem"
            onClick={() => void copySummary()}
            className="block w-full px-3 py-1.5 text-left hover:bg-bg"
          >
            Copy summary
          </button>
        </div>
      )}
    </div>
  )
}
