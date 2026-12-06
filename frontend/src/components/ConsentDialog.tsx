import { ShieldCheck } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

interface Props {
  open: boolean
  localTranscription: boolean
  onConfirm: () => void
  onCancel: () => void
}

/** Shown before every recording: a reminder to tell participants. */
export function ConsentDialog({ open, localTranscription, onConfirm, onCancel }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [agreed, setAgreed] = useState(false)

  useEffect(() => {
    const el = dialog.current
    if (!el) return
    if (open && !el.open) {
      setAgreed(false)
      el.showModal?.()
      el.setAttribute('open', '')
    }
    if (!open && el.open) {
      el.close?.()
      el.removeAttribute('open')
    }
  }, [open])

  if (!open) return null
  return (
    <dialog
      ref={dialog}
      aria-labelledby="consent-title"
      onCancel={(e) => {
        e.preventDefault()
        onCancel()
      }}
      className="m-auto max-w-md rounded-xl border border-border bg-surface p-6 text-text shadow-xl backdrop:bg-black/40"
    >
      <div className="flex items-center gap-2">
        <ShieldCheck aria-hidden className="size-5 text-accent" />
        <h2 id="consent-title" className="text-base font-semibold">
          Before you record
        </h2>
      </div>
      <ul className="mt-3 list-disc space-y-1.5 pl-5 text-sm text-muted">
        <li>Let everyone in the meeting know you are recording and taking notes.</li>
        <li>Recording laws differ by place; some require everyone's consent.</li>
        <li>
          {localTranscription
            ? 'Audio is transcribed on this Mac.'
            : 'Audio is sent to an external transcription service.'}{' '}
          AI notes send the transcript to your AI provider.
        </li>
      </ul>
      <label className="mt-4 flex items-center gap-2 text-sm">
        <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} />
        Participants know this meeting is being recorded
      </label>
      <div className="mt-5 flex justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="rounded-md border border-border px-3 py-1.5 text-sm"
        >
          Cancel
        </button>
        <button
          type="button"
          disabled={!agreed}
          onClick={onConfirm}
          className="rounded-md bg-recording px-3 py-1.5 text-sm font-medium text-on-recording disabled:opacity-50"
        >
          Start recording
        </button>
      </div>
    </dialog>
  )
}
