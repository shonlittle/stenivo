import { Lock } from 'lucide-react'
import { useId, useState } from 'react'

// The server enforces the same limits (domain/terms.py).
export const MAX_TERMS = 40
export const MAX_TERM_CHARS = 60

const parse = (text: string) => {
  const seen = new Set<string>()
  return text
    .split('\n')
    .map((line) => line.trim().replace(/\s+/g, ' '))
    .filter((term) => {
      const key = term.toLowerCase()
      if (!term || seen.has(key)) return false
      seen.add(key)
      return true
    })
}

interface Props {
  terms: string[]
  locked: boolean
  onSave: (terms: string[]) => Promise<unknown>
}

/** Words Whisper should know how to spell (M25), one per line; saves on blur. */
export function TermsField({ terms, locked, onSave }: Props) {
  const id = useId()
  const saved = terms.join('\n')
  const [text, setText] = useState(saved)
  const [shown, setShown] = useState(saved)
  if (shown !== saved) {
    // Saved (and tidied) by the server, or changed elsewhere.
    setShown(saved)
    setText(saved)
  }

  const parsed = parse(text)
  const problem =
    parsed.length > MAX_TERMS
      ? `At most ${MAX_TERMS}: Whisper has no room for more. Remove ${parsed.length - MAX_TERMS} to save.`
      : parsed.some((t) => t.length > MAX_TERM_CHARS)
        ? `Each line can have at most ${MAX_TERM_CHARS} characters. Shorten it to save.`
        : null

  const commit = () => {
    if (problem) return // keep what was typed, so nothing is lost
    if (parsed.join('\n') === saved) setText(saved)
    else void onSave(parsed)
  }

  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="flex items-center gap-1.5 text-sm font-medium">
          <label htmlFor={id}>Names and terms</label>
          {locked && (
            <span className="inline-flex items-center gap-1 text-xs font-normal text-muted">
              <Lock aria-hidden className="size-3" /> Set by the environment
            </span>
          )}
        </span>
        <span className="text-xs text-muted">
          {parsed.length} of {MAX_TERMS}
        </span>
      </div>
      <textarea
        id={id}
        rows={5}
        className="w-full rounded-md border border-border bg-surface px-3 py-1.5 text-sm disabled:opacity-60"
        value={text}
        disabled={locked}
        spellCheck={false}
        placeholder="One per line"
        aria-invalid={problem !== null}
        aria-describedby={`${id}-hint`}
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
      />
      {problem && (
        <p role="alert" className="text-xs text-recording">
          {problem}
        </p>
      )}
      <p id={`${id}-hint`} className="text-xs text-muted">
        People, products and companies the transcript should spell right. Participants of a meeting
        are added for you and count first. Used only by the speech model on this Mac; the list isn't
        sent to the AI provider.
      </p>
    </div>
  )
}
