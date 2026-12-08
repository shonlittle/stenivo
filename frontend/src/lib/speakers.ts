const NAMED: Record<string, string> = {
  Me: 'text-accent',
  Others: 'text-success',
}

// In-person voices (Speaker 1, Speaker 2, …) cycle through distinct colours,
// each AA-readable on the light and dark surfaces.
const NUMBERED = [
  'text-accent',
  'text-success',
  'text-amber-700 dark:text-amber-400',
  'text-violet-600 dark:text-violet-400',
  'text-pink-600 dark:text-pink-400',
  'text-cyan-700 dark:text-cyan-400',
] as const

/** Text colour class for a speaker label ('' for labels without one). */
export function speakerStyle(label: string): string {
  const named = NAMED[label]
  if (named) return named
  const n = /^Speaker (\d+)$/.exec(label)?.[1]
  return n ? (NUMBERED[(Number(n) - 1) % NUMBERED.length] ?? '') : ''
}
