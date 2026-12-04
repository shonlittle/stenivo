import { useQuery } from '@tanstack/react-query'
import { LayoutTemplate } from 'lucide-react'

import { getTemplates } from '../lib/settings'
import { MEETING_TYPES } from '../lib/types'

/** Built-in templates, read-only in Phase 1; specialised ones are listed as coming soon. */
export function TemplatesPage() {
  const templates = useQuery({ queryKey: ['templates'], queryFn: getTemplates })
  const comingSoon = MEETING_TYPES.filter(([value]) => value !== 'general' && value !== 'custom')

  return (
    <section className="mx-auto max-w-3xl">
      <h1 className="text-xl font-semibold tracking-tight">Templates</h1>
      <p className="mt-1 text-sm text-muted">
        A template decides what Stenivo pulls out of a meeting. Choose the default in Settings.
      </p>

      {templates.isError && (
        <p role="alert" className="mt-4 text-sm text-recording">
          {templates.error.message}
        </p>
      )}

      <div className="mt-5 space-y-4">
        {templates.data?.map((t) => (
          <article key={t.id} className="rounded-lg border border-border bg-surface p-4">
            <header className="flex items-center gap-2">
              <LayoutTemplate aria-hidden className="size-4 text-accent" />
              <h2 className="font-semibold">{t.name}</h2>
              {t.is_builtin && (
                <span className="rounded-full border border-border px-1.5 text-xs text-muted">
                  Built in · read-only
                </span>
              )}
            </header>
            <p className="mt-1 text-sm text-muted">{t.description}</p>
            <h3 className="mt-3 text-xs font-semibold tracking-wide text-muted uppercase">
              Summary
            </h3>
            <p className="text-sm">{t.definition.summary_guidance}</p>
            <h3 className="mt-3 text-xs font-semibold tracking-wide text-muted uppercase">
              Sections
            </h3>
            <ul className="mt-1 space-y-1 text-sm">
              {t.definition.sections.map((s) => (
                <li key={s.kind}>
                  <span className="font-medium">{s.title}</span>
                  {s.guidance && <span className="text-muted"> — {s.guidance}</span>}
                </li>
              ))}
            </ul>
          </article>
        ))}
      </div>

      <h2 className="mt-8 text-sm font-semibold">Coming soon</h2>
      <p className="text-xs text-muted">
        Templates tuned for these meetings, and your own custom templates.
      </p>
      <ul className="mt-3 grid gap-2 sm:grid-cols-2">
        {comingSoon.map(([value, label]) => (
          <li
            key={value}
            className="rounded-md border border-dashed border-border px-3 py-2 text-sm text-muted"
          >
            {label}
          </li>
        ))}
      </ul>
    </section>
  )
}
