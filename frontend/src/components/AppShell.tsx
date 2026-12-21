import {
  ListChecks,
  History,
  LayoutTemplate,
  MessagesSquare,
  Mic,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  Settings,
  Tags,
} from 'lucide-react'
import { useState } from 'react'
import { NavLink, Outlet } from 'react-router'

import { useDesktop } from '../hooks/useDesktop'
import { useMediaQuery } from '../hooks/useMediaQuery'
import { ProcessingBadges } from './ProcessingBadges'
import { RecordingIndicator } from './RecordingIndicator'
import { ReminderBanner } from './ReminderBanner'
import { ThemeToggle } from './ThemeToggle'

const NAV = [
  { to: '/meetings/new', label: 'New Meeting', icon: Mic },
  { to: '/meetings', label: 'Meeting History', icon: History, end: true },
  { to: '/action-items', label: 'Action items', icon: ListChecks },
  { to: '/topics', label: 'Topics', icon: Tags },
  { to: '/ask', label: 'Ask', icon: MessagesSquare },
  { to: '/templates', label: 'Templates', icon: LayoutTemplate },
  { to: '/settings', label: 'Settings', icon: Settings },
] as const

/** Beside a video call the window is narrow: the sidebar becomes an icon rail. */
const NARROW = '(max-width: 960px)'

export function AppShell() {
  const narrow = useMediaQuery(NARROW)
  // The user's choice holds until the window crosses the narrow breakpoint.
  const [choice, setChoice] = useState<{ narrow: boolean; collapsed: boolean } | null>(null)
  const collapsed = choice && choice.narrow === narrow ? choice.collapsed : narrow
  const { desktop, onTop, setOnTop } = useDesktop()

  return (
    <div className="flex h-full">
      <a
        href="#main"
        className="sr-only z-50 rounded-md bg-surface px-3 py-2 focus:not-sr-only focus:absolute focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <aside
        className={`flex shrink-0 flex-col border-r border-border bg-surface transition-[width] ${
          collapsed ? 'w-14' : 'w-56'
        }`}
      >
        <div className={`flex items-start pt-4 pb-3 ${collapsed ? 'justify-center px-1' : 'px-4'}`}>
          {!collapsed && (
            <div className="flex-1">
              <div className="text-lg font-semibold tracking-tight">Stenivo</div>
              <div className="text-xs text-muted">Be present. I'll take notes.</div>
            </div>
          )}
          <button
            type="button"
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={!collapsed}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            onClick={() => setChoice({ narrow, collapsed: !collapsed })}
            className="rounded-md p-1.5 text-muted hover:bg-accent-soft hover:text-text"
          >
            {collapsed ? (
              <PanelLeftOpen aria-hidden className="size-4" />
            ) : (
              <PanelLeftClose aria-hidden className="size-4" />
            )}
          </button>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 px-2">
          {NAV.map(({ to, label, icon: Icon, ...rest }) => (
            <NavLink
              key={to}
              to={to}
              end={'end' in rest}
              title={collapsed ? label : undefined}
              className={({ isActive }) =>
                `flex items-center gap-2.5 rounded-md py-2 text-sm ${
                  collapsed ? 'justify-center px-0' : 'px-3'
                } ${
                  isActive
                    ? 'bg-accent-soft font-medium text-accent'
                    : 'text-muted hover:bg-accent-soft/60 hover:text-text'
                }`
              }
            >
              <Icon aria-hidden className="size-4 shrink-0" />
              <span className={collapsed ? 'sr-only' : undefined}>{label}</span>
            </NavLink>
          ))}
        </nav>
        <RecordingIndicator compact={collapsed} />
        <div
          className={`flex border-t border-border p-2 ${collapsed ? 'flex-col items-center gap-1' : 'flex-col gap-0.5'}`}
        >
          {desktop && (
            <button
              type="button"
              aria-pressed={onTop}
              aria-label="Keep window on top"
              title="Keep window on top"
              onClick={() => setOnTop(!onTop)}
              className={`inline-flex items-center gap-2 rounded-md px-2 py-1.5 text-xs hover:bg-accent-soft hover:text-text ${
                onTop ? 'text-accent' : 'text-muted'
              }`}
            >
              <Pin aria-hidden className="size-4" />
              {!collapsed && (onTop ? 'On top of other windows' : 'Keep on top')}
            </button>
          )}
          <ThemeToggle compact={collapsed} />
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-end border-b border-border bg-surface px-5 py-2.5">
          <ProcessingBadges />
        </header>
        <ReminderBanner />
        <main id="main" tabIndex={-1} className="min-h-0 flex-1 overflow-auto p-6 outline-none">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
