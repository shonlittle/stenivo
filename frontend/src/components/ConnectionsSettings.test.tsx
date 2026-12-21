import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { McpClientConfig, UserSettings } from '../lib/types'
import { SETTINGS, mockApi } from '../test/api'
import { ConnectionsSettings } from './ConnectionsSettings'

const CONFIG: McpClientConfig = {
  command: '/Users/me/stenivo/.venv/bin/stenivo-mcp',
  args: [],
  env: {},
  claude_desktop:
    '{\n  "mcpServers": {\n    "stenivo": {\n      "command": "/Users/me/stenivo/.venv/bin/stenivo-mcp",\n      "args": []\n    }\n  }\n}',
  claude_code: 'claude mcp add --scope user stenivo -- /Users/me/stenivo/.venv/bin/stenivo-mcp',
}

function renderPanel(
  values: Partial<UserSettings> = {},
  {
    locked = new Set<string>(),
    copy = vi.fn(() => Promise.resolve()),
  }: { locked?: Set<string>; copy?: (text: string) => Promise<void> } = {},
) {
  const save = vi.fn(() => Promise.resolve())
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ConnectionsSettings
        values={{ ...SETTINGS.values, ...values } as UserSettings}
        locked={locked}
        save={save}
        copy={copy}
      />
    </QueryClientProvider>,
  )
  return { save, copy }
}

const reading = () =>
  screen.getByRole('checkbox', { name: /Let Claude and other MCP apps read my meetings/ })
const transcripts = () => screen.getByRole('checkbox', { name: /Include transcripts/ })

describe('ConnectionsSettings (M21)', () => {
  it('is off by default, with transcripts greyed out and no setup text', () => {
    const { calls } = mockApi({})
    renderPanel()
    expect(reading()).not.toBeChecked()
    expect(transcripts()).toBeDisabled()
    expect(screen.queryByText('Claude Desktop')).not.toBeInTheDocument()
    expect(calls).toEqual([]) // nothing fetched while off
    expect(screen.getByText(/sent to that app's AI provider/)).toBeInTheDocument()
  })

  it('turns reading on', async () => {
    mockApi({})
    const { save } = renderPanel()
    await userEvent.click(reading())
    expect(save).toHaveBeenCalledWith({ mcp_enabled: true })
  })

  it('shows the setup for Claude Desktop and Claude Code and copies it', async () => {
    mockApi({ 'GET /settings/mcp-config': CONFIG })
    const { save, copy } = renderPanel({ mcp_enabled: true })
    expect(await screen.findByText(/"stenivo": \{/)).toBeInTheDocument()
    expect(screen.getByText(CONFIG.claude_code)).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Copy Claude Code setup' }))
    expect(copy).toHaveBeenCalledWith(CONFIG.claude_code)
    expect(await screen.findByText('Copied')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Copy Claude Desktop setup' }))
    expect(copy).toHaveBeenLastCalledWith(CONFIG.claude_desktop)

    expect(transcripts()).toBeEnabled()
    await userEvent.click(transcripts())
    await waitFor(() => expect(save).toHaveBeenCalledWith({ mcp_transcripts: true }))
  })

  it('says when the setup text cannot be loaded', async () => {
    mockApi({
      'GET /settings/mcp-config': () =>
        Response.json({ detail: 'Something went wrong' }, { status: 500 }),
    })
    renderPanel({ mcp_enabled: true })
    expect(await screen.findByRole('alert')).toHaveTextContent(/Couldn't load the setup text/)
  })

  it('shows environment-locked switches as read-only', () => {
    mockApi({ 'GET /settings/mcp-config': CONFIG })
    renderPanel({ mcp_enabled: true }, { locked: new Set(['mcp_enabled']) })
    expect(reading()).toBeDisabled()
    expect(screen.getByLabelText('Set by the environment')).toBeInTheDocument()
  })
})
