import { History, LayoutTemplate, Mic, Settings } from 'lucide-react'
import { NavLink, Outlet } from 'react-router'

import { ProcessingBadges } from './ProcessingBadges'
import { RecordingIndicator } from './RecordingIndicator'
import { ThemeToggle } from './ThemeToggle'

const NAV = [
  { to: '/meetings/new', label: 'New Meeting', icon: Mic },
  { to: '/meetings', label: 'Meeting History', icon: History, end: true },
  { to: '/templates', label: 'Templates', icon: LayoutTemplate },
  { to: '/settings', label: 'Settings', icon: Settings },
] as const

export function AppShell() {
  return (
    <div className="flex h-full">
      <aside className="flex w-56 shrink-0 flex-col border-r border-border bg-surface">
        <div className="px-4 pt-5 pb-4">
          <div className="text-lg font-semibold tracking-tight">Stenivo</div>
          <div className="text-xs text-muted">Be present. I'll take notes.</div>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 px-2">
          {NAV.map(({ to, label, icon: Icon, ...rest }) => (
            <NavLink
              key={to}
              to={to}
              end={'end' in rest}
              className={({ isActive }) =>
                `flex items-center gap-2.5 rounded-md px-3 py-2 text-sm ${
                  isActive
                    ? 'bg-accent-soft font-medium text-accent'
                    : 'text-muted hover:bg-accent-soft/60 hover:text-text'
                }`
              }
            >
              <Icon aria-hidden className="size-4" />
              {label}
            </NavLink>
          ))}
        </nav>
        <RecordingIndicator />
        <div className="border-t border-border p-2">
          <ThemeToggle />
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-end border-b border-border bg-surface px-5 py-2.5">
          <ProcessingBadges />
        </header>
        <main className="min-h-0 flex-1 overflow-auto p-6">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
