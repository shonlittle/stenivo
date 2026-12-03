import { useState } from 'react'

import { useAutosave } from '../hooks/useAutosave'
import { saveManualNotes } from '../lib/meetings'

const STATUS_TEXT = {
  idle: '',
  pending: 'Unsaved changes',
  saving: 'Saving…',
  saved: 'Saved',
  error: 'Could not save — retrying on your next edit',
} as const

/** The user's own notes. Saved automatically; never touched by AI. */
export function ManualNotes({ meetingId, initial }: { meetingId: string; initial: string }) {
  const [text, setText] = useState(initial)
  const state = useAutosave(text, (value) => saveManualNotes(meetingId, value))
  return (
    <div className="flex h-full flex-col">
      <textarea
        aria-label="My notes"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Your own notes. Markdown is fine. AI never edits these."
        className="min-h-0 flex-1 resize-none bg-transparent px-4 py-3 text-sm leading-relaxed outline-none"
      />
      <p
        className={`px-4 py-1.5 text-right text-xs ${state === 'error' ? 'text-recording' : 'text-muted'}`}
        role="status"
      >
        {STATUS_TEXT[state]}
      </p>
    </div>
  )
}
