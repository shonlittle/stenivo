import { useEffect, useId, useRef } from 'react'

interface Props {
  open: boolean
  title: string
  children: React.ReactNode
  confirmLabel: string
  /** Destructive actions use the warning colour. */
  danger?: boolean
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}

/** Modal yes/no question, e.g. before deleting a meeting. */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const titleId = useId()

  useEffect(() => {
    const el = dialog.current
    if (!el) return
    if (open && !el.open) {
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
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault()
        onCancel()
      }}
      className="m-auto max-w-md rounded-xl border border-border bg-surface p-6 text-text shadow-xl backdrop:bg-black/40"
    >
      <h2 id={titleId} className="text-base font-semibold">
        {title}
      </h2>
      <div className="mt-2 space-y-2 text-sm text-muted">{children}</div>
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
          disabled={busy}
          onClick={onConfirm}
          className={`rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${
            danger ? 'bg-recording text-on-recording' : 'bg-accent text-on-accent'
          }`}
        >
          {confirmLabel}
        </button>
      </div>
    </dialog>
  )
}
