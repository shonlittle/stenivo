import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { LocalModelsView, UserSettings } from '../lib/types'
import { SETTINGS, mockApi } from '../test/api'
import { LocalModelSettings } from './LocalModelSettings'

const RUNNING: LocalModelsView = {
  url: 'http://127.0.0.1:11434',
  reachable: true,
  models: [
    { name: 'llama3.2:latest', size_bytes: 2_000_000_000, parameter_size: '3.2B' },
    { name: 'qwen3:8b', size_bytes: 5_200_000_000, parameter_size: null },
  ],
  error: null,
}

function renderPanel(values: Partial<UserSettings> = {}, locked = new Set<string>()) {
  const save = vi.fn((_patch: Partial<UserSettings>) => Promise.resolve())
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <LocalModelSettings
        values={{ ...SETTINGS.values, llm_provider: 'ollama', ...values } as UserSettings}
        locked={locked}
        save={save}
      />
    </QueryClientProvider>,
  )
  return { save }
}

const live = () => screen.getByRole('combobox', { name: /Model during the meeting/ })
const summary = () => screen.getByRole('combobox', { name: /Model for the summary/ })
const address = () => screen.getByRole('textbox', { name: /Ollama address/ })

describe('LocalModelSettings (M22)', () => {
  it('lists the models Ollama has and saves the chosen ones', async () => {
    mockApi({ 'GET /llm/ollama/models': RUNNING })
    const { save } = renderPanel()
    expect(await screen.findByText('Ollama is running with 2 models.')).toBeInTheDocument()
    expect(live()).toHaveValue('')
    expect(
      within(live()).getByRole('option', { name: 'llama3.2:latest — 3.2B' }),
    ).toBeInTheDocument()

    await userEvent.selectOptions(live(), 'qwen3:8b')
    expect(save).toHaveBeenCalledWith({ ollama_incremental_model: 'qwen3:8b' })
    await userEvent.selectOptions(summary(), 'llama3.2:latest')
    expect(save).toHaveBeenCalledWith({ ollama_final_model: 'llama3.2:latest' })
    expect(screen.getByText(/Everything stays on this Mac/)).toBeInTheDocument()
  })

  it('says when Ollama is not running, links to it, and checks again', async () => {
    let up = false
    const { calls } = mockApi({
      'GET /llm/ollama/models': () =>
        up
          ? RUNNING
          : {
              ...RUNNING,
              reachable: false,
              models: [],
              error: "Ollama isn't running on this Mac. Start it, or choose Claude in Settings.",
            },
    })
    renderPanel()
    expect(await screen.findByText(/Ollama isn't running on this Mac/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Get Ollama' })).toHaveAttribute(
      'href',
      'https://ollama.com',
    )
    up = true
    await userEvent.click(screen.getByRole('button', { name: /Check again/ }))
    expect(await screen.findByText('Ollama is running with 2 models.')).toBeInTheDocument()
    expect(calls.filter((c) => c.url === '/api/llm/ollama/models')).toHaveLength(2)
  })

  it('explains how to get a model when Ollama has none', async () => {
    mockApi({ 'GET /llm/ollama/models': { ...RUNNING, models: [] } })
    renderPanel()
    expect(await screen.findByText(/has no models yet/)).toBeInTheDocument()
  })

  it('keeps a saved model that Ollama no longer has, marked as missing', async () => {
    mockApi({ 'GET /llm/ollama/models': RUNNING })
    renderPanel({ ollama_incremental_model: 'mistral:7b' })
    await screen.findByText('Ollama is running with 2 models.')
    expect(live()).toHaveValue('mistral:7b')
    expect(
      within(live()).getByRole('option', { name: 'mistral:7b (not in Ollama)' }),
    ).toBeInTheDocument()
  })

  it('saves a new address on Enter, not on every key', async () => {
    mockApi({ 'GET /llm/ollama/models': RUNNING })
    const { save } = renderPanel()
    await userEvent.clear(address())
    await userEvent.type(address(), 'http://localhost:11500')
    expect(save).not.toHaveBeenCalled()
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(save).toHaveBeenCalledWith({ ollama_url: 'http://localhost:11500' }))
  })

  it('locks fields set by the environment', async () => {
    mockApi({ 'GET /llm/ollama/models': RUNNING })
    renderPanel({}, new Set(['ollama_url', 'ollama_final_model']))
    await screen.findByText('Ollama is running with 2 models.')
    expect(address()).toBeDisabled()
    expect(summary()).toBeDisabled()
    expect(live()).toBeEnabled()
  })
})
