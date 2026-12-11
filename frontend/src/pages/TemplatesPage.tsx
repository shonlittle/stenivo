import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Copy, LayoutTemplate, Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'

import { ConfirmDialog } from '../components/ConfirmDialog'
import { TemplateEditor } from '../components/TemplateEditor'
import { deleteTemplate, duplicateTemplate, getTemplates, updateTemplate } from '../lib/templates'
import type { Template, TemplatePatch } from '../lib/types'

/** Built-in templates (read-only) and your own, made by duplicating one (D28). */
export function TemplatesPage() {
  const client = useQueryClient()
  const templates = useQuery({ queryKey: ['templates'], queryFn: getTemplates })
  const [editing, setEditing] = useState<string | null>(null)
  const [deleting, setDeleting] = useState<Template | null>(null)
  const [error, setError] = useState<string | null>(null)

  const refresh = () => client.invalidateQueries({ queryKey: ['templates'] })

  const duplicate = useMutation({
    mutationFn: (from: Template) => duplicateTemplate(from.id),
    onSuccess: async (made) => {
      setError(null)
      await refresh()
      setEditing(made.id)
    },
    onError: (e: Error) => setError(e.message),
  })

  const remove = useMutation({
    mutationFn: (t: Template) => deleteTemplate(t.id),
    onSuccess: async () => {
      setDeleting(null)
      setError(null)
      await refresh()
      void client.invalidateQueries({ queryKey: ['settings'] })
    },
    onError: (e: Error) => {
      setDeleting(null)
      setError(e.message)
    },
  })

  const save = async (id: string, patch: TemplatePatch) => {
    await updateTemplate(id, patch)
    await refresh()
    setEditing(null)
  }

  return (
    <section className="mx-auto max-w-3xl">
      <h1 className="text-xl font-semibold tracking-tight">Templates</h1>
      <p className="mt-1 text-sm text-muted">
        A template decides what Stenivo pulls out of a meeting. Each meeting type uses its own
        template; you can pick another on the New meeting form. To make your own, duplicate one. A
        meeting keeps the template it started with, so editing one never changes old notes.
      </p>

      {(templates.isError || error) && (
        <p role="alert" className="mt-4 text-sm text-recording">
          {error ?? templates.error?.message}
        </p>
      )}

      <div className="mt-5 space-y-4">
        {templates.data?.map((t) => (
          <article
            key={t.id}
            aria-label={t.name}
            className="rounded-lg border border-border bg-surface p-4"
          >
            <header className="flex flex-wrap items-center gap-2">
              <LayoutTemplate aria-hidden className="size-4 text-accent" />
              <h2 className="font-semibold">{t.name}</h2>
              <span className="rounded-full border border-border px-1.5 text-xs text-muted">
                {t.is_builtin ? 'Built in · read-only' : 'Yours'}
              </span>
              <div className="ml-auto flex gap-1">
                <IconButton
                  label={`Duplicate ${t.name}`}
                  onClick={() => duplicate.mutate(t)}
                  disabled={duplicate.isPending}
                >
                  <Copy aria-hidden className="size-4" /> Duplicate
                </IconButton>
                {!t.is_builtin && editing !== t.id && (
                  <>
                    <IconButton label={`Edit ${t.name}`} onClick={() => setEditing(t.id)}>
                      <Pencil aria-hidden className="size-4" /> Edit
                    </IconButton>
                    <IconButton label={`Delete ${t.name}`} onClick={() => setDeleting(t)}>
                      <Trash2 aria-hidden className="size-4" /> Delete
                    </IconButton>
                  </>
                )}
              </div>
            </header>
            {editing === t.id ? (
              <TemplateEditor
                template={t}
                onSave={(patch) => save(t.id, patch)}
                onCancel={() => setEditing(null)}
              />
            ) : (
              <TemplateSummary template={t} />
            )}
          </article>
        ))}
      </div>

      <ConfirmDialog
        open={deleting !== null}
        title={`Delete “${deleting?.name ?? ''}”?`}
        confirmLabel="Delete template"
        danger
        busy={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
        onCancel={() => setDeleting(null)}
      >
        Meetings that already recorded keep their notes. Meetings not started yet will use the
        General template.
      </ConfirmDialog>
    </section>
  )
}

function TemplateSummary({ template }: { template: Template }) {
  return (
    <>
      {template.description && <p className="mt-1 text-sm text-muted">{template.description}</p>}
      <h3 className="mt-3 text-xs font-semibold tracking-wide text-muted uppercase">Summary</h3>
      <p className="text-sm">{template.definition.summary_guidance}</p>
      <h3 className="mt-3 text-xs font-semibold tracking-wide text-muted uppercase">Sections</h3>
      <ul className="mt-1 space-y-1 text-sm">
        {template.definition.sections.map((s) => (
          <li key={s.kind}>
            <span className="font-medium">{s.title}</span>
            {s.guidance && <span className="text-muted"> — {s.guidance}</span>}
          </li>
        ))}
      </ul>
    </>
  )
}

function IconButton({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string
  onClick: () => void
  disabled?: boolean
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      disabled={disabled}
      className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs hover:border-accent disabled:opacity-50"
    >
      {children}
    </button>
  )
}
