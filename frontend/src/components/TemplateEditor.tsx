import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react'
import { type FormEvent, useState } from 'react'

import { LIMITS, NOTE_KINDS } from '../lib/templates'
import type { NoteKind, Template, TemplatePatch, TemplateSection } from '../lib/types'

const field = 'w-full rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm'

interface Props {
  template: Template
  onSave: (patch: TemplatePatch) => Promise<void>
  onCancel: () => void
}

/** Edit a custom template: name, description, summary guidance and sections (D28). */
export function TemplateEditor({ template, onSave, onCancel }: Props) {
  const [name, setName] = useState(template.name)
  const [description, setDescription] = useState(template.description)
  const [summary, setSummary] = useState(template.definition.summary_guidance)
  const [sections, setSections] = useState<TemplateSection[]>(template.definition.sections)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const used = new Set(sections.map((s) => s.kind))
  const unused = NOTE_KINDS.filter(([kind]) => !used.has(kind))

  const change = (index: number, patch: Partial<TemplateSection>) =>
    setSections((all) => all.map((s, i) => (i === index ? { ...s, ...patch } : s)))
  const move = (index: number, by: -1 | 1) =>
    setSections((all) => {
      const next = [...all]
      const [item] = next.splice(index, 1)
      if (item) next.splice(index + by, 0, item)
      return next
    })
  const remove = (index: number) => setSections((all) => all.filter((_, i) => i !== index))
  const add = () => {
    const first = unused[0]
    if (!first) return
    const [kind, label] = first
    setSections((all) => [...all, { kind, title: label, guidance: '' }])
  }

  const problem = !name.trim()
    ? 'Give the template a name.'
    : !summary.trim()
      ? 'Say what the summary should cover.'
      : sections.length === 0
        ? 'Keep at least one section.'
        : sections.some((s) => !s.title.trim())
          ? 'Every section needs a title.'
          : null

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    if (problem) return
    setBusy(true)
    setError(null)
    try {
      await onSave({
        name: name.trim(),
        description: description.trim(),
        definition: {
          summary_guidance: summary.trim(),
          sections: sections.map((s) => ({
            ...s,
            title: s.title.trim(),
            guidance: s.guidance.trim(),
          })),
        },
      })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="mt-3 space-y-3" aria-label={`Edit ${template.name}`}>
      <label className="block space-y-1">
        <span className="text-sm font-medium">Name</span>
        <input
          className={field}
          value={name}
          maxLength={LIMITS.name}
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      <label className="block space-y-1">
        <span className="text-sm font-medium">Description</span>
        <input
          className={field}
          value={description}
          maxLength={LIMITS.description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <label className="block space-y-1">
        <span className="text-sm font-medium">Summary guidance</span>
        <textarea
          className={field}
          rows={2}
          value={summary}
          maxLength={LIMITS.summary}
          onChange={(e) => setSummary(e.target.value)}
        />
      </label>

      <fieldset className="space-y-2">
        <legend className="text-sm font-medium">Sections</legend>
        <p className="text-xs text-muted">
          Each section collects one kind of note. Guidance says what to look for; it can't change
          Stenivo's rules (notes still need transcript evidence).
        </p>
        <ol className="space-y-2">
          {sections.map((section, index) => (
            <li
              key={section.kind}
              className="rounded-md border border-border p-2"
              aria-label={`Section ${index + 1}`}
            >
              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="Kind"
                  className="rounded-md border border-border bg-surface px-2 py-1.5 text-sm"
                  value={section.kind}
                  onChange={(e) => change(index, { kind: e.target.value as NoteKind })}
                >
                  {NOTE_KINDS.filter(([kind]) => kind === section.kind || !used.has(kind)).map(
                    ([kind, label]) => (
                      <option key={kind} value={kind}>
                        {label}
                      </option>
                    ),
                  )}
                </select>
                <input
                  aria-label="Title"
                  className={`${field} min-w-40 flex-1`}
                  value={section.title}
                  maxLength={LIMITS.title}
                  onChange={(e) => change(index, { title: e.target.value })}
                />
                <button
                  type="button"
                  aria-label={`Move ${section.title || 'section'} up`}
                  disabled={index === 0}
                  onClick={() => move(index, -1)}
                  className="rounded p-1 text-muted hover:text-text disabled:opacity-30"
                >
                  <ArrowUp aria-hidden className="size-4" />
                </button>
                <button
                  type="button"
                  aria-label={`Move ${section.title || 'section'} down`}
                  disabled={index === sections.length - 1}
                  onClick={() => move(index, 1)}
                  className="rounded p-1 text-muted hover:text-text disabled:opacity-30"
                >
                  <ArrowDown aria-hidden className="size-4" />
                </button>
                <button
                  type="button"
                  aria-label={`Remove ${section.title || 'section'}`}
                  disabled={sections.length === 1}
                  onClick={() => remove(index)}
                  className="rounded p-1 text-muted hover:text-recording disabled:opacity-30"
                >
                  <X aria-hidden className="size-4" />
                </button>
              </div>
              <input
                aria-label="Guidance"
                placeholder="Optional: what to look for"
                className={`${field} mt-2`}
                value={section.guidance}
                maxLength={LIMITS.guidance}
                onChange={(e) => change(index, { guidance: e.target.value })}
              />
            </li>
          ))}
        </ol>
        {unused.length > 0 && (
          <button
            type="button"
            onClick={add}
            className="inline-flex items-center gap-1 text-sm text-accent hover:underline"
          >
            <Plus aria-hidden className="size-4" /> Add section
          </button>
        )}
      </fieldset>

      {(problem || error) && (
        <p role="alert" className="text-sm text-recording">
          {error ?? problem}
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={busy || Boolean(problem)}
          className="rounded-md bg-accent px-3 py-1.5 text-sm font-semibold text-on-accent disabled:opacity-50"
        >
          {busy ? 'Saving…' : 'Save'}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded-md border border-border px-3 py-1.5 text-sm"
        >
          Cancel
        </button>
      </div>
    </form>
  )
}
