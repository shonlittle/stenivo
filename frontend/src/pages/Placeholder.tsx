interface PlaceholderProps {
  title: string
  description: string
  milestone: string
}

/** Stand-in for screens that later milestones build (see PLAN.md). */
export function Placeholder({ title, description, milestone }: PlaceholderProps) {
  return (
    <section className="mx-auto max-w-2xl">
      <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
      <p className="mt-2 text-muted">{description}</p>
      <p className="mt-6 inline-block rounded-md border border-dashed border-border px-3 py-2 text-xs text-muted">
        Arrives in {milestone}
      </p>
    </section>
  )
}
