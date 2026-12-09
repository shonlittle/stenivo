import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Loader2, Send, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { formatClock } from '../lib/live'
import { askChat, clearChat, getChat } from '../lib/meetings'
import type { ChatMessage, ChatView } from '../lib/types'
import { ConfirmDialog } from './ConfirmDialog'

const MAX_QUESTION = 2000
const MAX_CHIPS = 6
const EXAMPLES = ['What did we decide?', 'Who agreed to do what?', 'What is still open?']

interface Props {
  meetingId: string
  segmentStart: (segmentId: number) => number | undefined
  onJump: (segmentId: number) => void
}

/** Ask the meeting: answers come from its transcript and link to the lines they rest on. */
export function ChatPanel({ meetingId, segmentStart, onJump }: Props) {
  const client = useQueryClient()
  const key = ['chat', meetingId]
  const chat = useQuery({ queryKey: key, queryFn: () => getChat(meetingId) })
  const [draft, setDraft] = useState('')
  const [confirmClear, setConfirmClear] = useState(false)
  const end = useRef<HTMLDivElement>(null)

  const ask = useMutation({
    mutationFn: (question: string) => askChat(meetingId, question),
    onSuccess: (exchange) => {
      client.setQueryData<ChatView>(key, (old) =>
        old ? { ...old, messages: [...old.messages, ...exchange] } : old,
      )
      setDraft('')
    },
  })
  const clear = useMutation({
    mutationFn: () => clearChat(meetingId),
    onSuccess: () => {
      client.setQueryData<ChatView>(key, (old) => (old ? { ...old, messages: [] } : old))
      setConfirmClear(false)
    },
  })

  const messages = chat.data?.messages ?? []
  const pending = ask.isPending ? ask.variables : null

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: 'end' })
  }, [messages.length, pending])

  const submit = () => {
    const question = draft.trim()
    if (!question || ask.isPending) return
    ask.mutate(question)
  }

  return (
    <div className="flex h-full flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3" aria-live="polite">
        {chat.isError && (
          <p role="alert" className="text-sm text-recording">
            {chat.error.message}
          </p>
        )}
        {chat.isSuccess && messages.length === 0 && !pending && (
          <div className="space-y-2 text-sm text-muted">
            <p>Ask anything about this meeting. Answers come only from its transcript.</p>
            <div className="flex flex-wrap gap-1.5">
              {EXAMPLES.map((example) => (
                <button
                  key={example}
                  type="button"
                  onClick={() => setDraft(example)}
                  className="rounded-full border border-border px-2.5 py-0.5 hover:border-accent hover:text-accent"
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        )}
        <ol className="space-y-3" aria-label="Questions and answers">
          {messages.map((message) => (
            <Message
              key={message.id}
              message={message}
              segmentStart={segmentStart}
              onJump={onJump}
            />
          ))}
          {pending && (
            <>
              <li className="ml-8 rounded-lg bg-accent-soft px-3 py-2 text-sm whitespace-pre-wrap">
                {pending}
              </li>
              <li role="status" className="flex items-center gap-2 text-sm text-muted">
                <Loader2 aria-hidden className="size-4 animate-spin" />
                Reading the meeting…
              </li>
            </>
          )}
        </ol>
        <div ref={end} />
      </div>

      <form
        className="border-t border-border px-4 py-2"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        {ask.isError && (
          <p role="alert" className="mb-1 text-sm text-recording">
            {ask.error.message}
          </p>
        )}
        <div className="flex items-end gap-2">
          <textarea
            aria-label="Ask about this meeting"
            placeholder="Ask about this meeting…"
            rows={2}
            maxLength={MAX_QUESTION}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                submit()
              }
            }}
            className="min-h-0 flex-1 resize-none rounded-md border border-border bg-bg px-2 py-1.5 text-sm outline-none focus:border-accent"
          />
          <button
            type="submit"
            aria-label="Ask"
            disabled={ask.isPending || !draft.trim()}
            className="rounded-md bg-accent p-2 text-on-accent disabled:opacity-40"
          >
            <Send aria-hidden className="size-4" />
          </button>
        </div>
        <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted">
          <span>Questions and answers are kept with this meeting.</span>
          {messages.length > 0 && (
            <button
              type="button"
              onClick={() => setConfirmClear(true)}
              disabled={ask.isPending}
              className="flex shrink-0 items-center gap-1 whitespace-nowrap hover:text-recording disabled:opacity-40"
            >
              <Trash2 aria-hidden className="size-3" />
              Clear chat
            </button>
          )}
        </div>
      </form>

      <ConfirmDialog
        open={confirmClear}
        title="Clear this chat?"
        confirmLabel="Clear"
        danger
        busy={clear.isPending}
        onConfirm={() => clear.mutate()}
        onCancel={() => setConfirmClear(false)}
      >
        <p>The questions and answers about this meeting are deleted. The meeting stays.</p>
        {clear.isError && (
          <p role="alert" className="text-recording">
            {clear.error.message}
          </p>
        )}
      </ConfirmDialog>
    </div>
  )
}

function Message({
  message,
  segmentStart,
  onJump,
}: {
  message: ChatMessage
  segmentStart: Props['segmentStart']
  onJump: Props['onJump']
}) {
  if (message.role === 'user') {
    return (
      <li className="ml-8 rounded-lg bg-accent-soft px-3 py-2 text-sm whitespace-pre-wrap">
        {message.text}
      </li>
    )
  }
  const chips = message.evidence.slice(0, MAX_CHIPS)
  return (
    <li className="mr-8 text-sm" data-testid="chat-answer">
      <p className={`whitespace-pre-wrap ${message.not_in_meeting ? 'text-muted italic' : ''}`}>
        {message.text}
      </p>
      {(chips.length > 0 || message.partial) && (
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          {chips.map((segmentId) => {
            const start = segmentStart(segmentId)
            const label = start === undefined ? `#${segmentId}` : formatClock(start)
            return (
              <button
                key={segmentId}
                type="button"
                onClick={() => onJump(segmentId)}
                aria-label={`Show source at ${label}`}
                className="rounded border border-border px-1 font-mono tabular-nums hover:border-accent hover:text-accent"
              >
                {label}
              </button>
            )
          })}
          {message.evidence.length > MAX_CHIPS && (
            <span>+{message.evidence.length - MAX_CHIPS}</span>
          )}
          {message.partial && <span>· from the latest part of a very long transcript</span>}
        </div>
      )}
    </li>
  )
}
