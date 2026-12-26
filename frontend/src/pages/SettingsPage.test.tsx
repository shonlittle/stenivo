import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'

import { APP_INFO, DEVICES, GENERAL, RETENTION, SETTINGS, mockApi } from '../test/api'
import { SettingsPage } from './SettingsPage'

const CALENDAR_NOT_ASKED = { enabled: false, status: 'not_asked', calendars: [], selected_ids: [] }
const CALENDARS = [
  { id: 'work', title: 'Work', color: '#3b82f6', account: 'iCloud' },
  { id: 'home', title: 'Home', color: null, account: 'iCloud' },
  { id: 'team', title: 'Team', color: null, account: 'Exchange' },
]

const READY = { provider: 'faster-whisper', is_local: true, model: 'base', state: 'ready' }

function routes(overrides: Record<string, unknown> = {}) {
  return {
    'GET /info': APP_INFO,
    'GET /devices': DEVICES,
    'GET /transcription': READY,
    'GET /transcription/voices': {
      ...READY,
      provider: 'sherpa-onnx',
      model: 'campplus-en-voxceleb',
    },
    'GET /settings/credentials': [{ provider: 'anthropic', configured: false, source: 'none' }],
    'GET /settings': SETTINGS,
    'GET /retention': RETENTION,
    'GET /templates': [GENERAL],
    'GET /calendar': CALENDAR_NOT_ASKED,
    'PATCH /settings': (init: RequestInit | undefined) => ({
      ...SETTINGS,
      values: { ...SETTINGS.values, ...(JSON.parse(String(init?.body)) as object) },
    }),
    ...overrides,
  }
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  )
}

const patches = (calls: { method: string; url: string; body: unknown }[]) =>
  calls.filter((c) => c.method === 'PATCH').map((c) => c.body)

describe('SettingsPage', () => {
  it('turns voice separation off and offers the voice model when it is missing', async () => {
    const { calls } = mockApi(
      routes({
        'GET /transcription/voices': {
          ...READY,
          provider: 'sherpa-onnx',
          model: 'campplus-en-voxceleb',
          state: 'missing',
        },
        'POST /transcription/voices/prepare': { ...READY, state: 'downloading' },
      }),
    )
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /download voice model/i }))
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/transcription/voices/prepare')).toBe(true),
    )
    await userEvent.click(screen.getByLabelText(/tell voices apart in person/i))
    expect(patches(calls).at(-1)).toEqual({ voice_separation: false })
    expect(await screen.findByText('Saved — applies to the next recording')).toBeInTheDocument()
  })

  it('saves a choice immediately and says when it applies', async () => {
    const { calls } = mockApi(routes())
    renderPage()
    await userEvent.selectOptions(
      await screen.findByLabelText('Model for the final summary'),
      'claude-sonnet-5-5',
    )
    expect(patches(calls)).toEqual([{ final_model: 'claude-sonnet-5-5' }])
    expect(await screen.findByText('Saved')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Speech model'), 'small')
    expect(patches(calls).at(-1)).toEqual({ whisper_model: 'small' })
    expect(await screen.findByText('Saved — applies to the next recording')).toBeInTheDocument()
  })

  it('saves names and terms for the next recording', async () => {
    const { calls } = mockApi(routes())
    renderPage()
    await userEvent.type(await screen.findByLabelText('Names and terms'), 'Quorvia{Enter}Zentrix')
    await userEvent.tab()
    expect(patches(calls)).toEqual([{ terms: ['Quorvia', 'Zentrix'] }])
    expect(await screen.findByText('Saved — applies to the next recording')).toBeInTheDocument()
  })

  it('sets when a meeting that seems over is stopped, or turns it off', async () => {
    const { calls } = mockApi(routes())
    renderPage()
    await userEvent.selectOptions(await screen.findByLabelText('Ask after this much silence'), '15')
    expect(patches(calls).at(-1)).toEqual({ end_silence_minutes: 15 })
    await userEvent.selectOptions(screen.getByLabelText('Stop if nobody answers within'), '5')
    expect(patches(calls).at(-1)).toEqual({ end_countdown_minutes: 5 })
    expect(await screen.findByText('Saved — applies to the next recording')).toBeInTheDocument()
    await userEvent.click(screen.getByLabelText(/stop recording when a meeting seems over/i))
    expect(patches(calls).at(-1)).toEqual({ end_detection: false })
    await waitFor(() =>
      expect(screen.queryByLabelText('Ask after this much silence')).not.toBeInTheDocument(),
    )
  })

  it('turns finding topics after each meeting off', async () => {
    const { calls } = mockApi(routes())
    renderPage()
    const box = await screen.findByLabelText(/find topics after each meeting/i)
    expect(box).toBeChecked()
    await userEvent.click(box)
    expect(patches(calls).at(-1)).toEqual({ find_topics: false })
  })

  it('saves numbers on blur and rejects out-of-range values', async () => {
    const { calls } = mockApi(routes())
    renderPage()
    const interval = await screen.findByLabelText('Update notes every (seconds)')
    await userEvent.clear(interval)
    await userEvent.type(interval, '5')
    await userEvent.tab()
    expect(patches(calls)).toEqual([])
    expect(interval).toHaveValue(90)
    await userEvent.clear(interval)
    await userEvent.type(interval, '120{Enter}')
    expect(patches(calls)).toEqual([{ notes_interval_seconds: 120 }])
  })

  it('shows environment-locked settings as read-only', async () => {
    mockApi(routes({ 'GET /settings': { ...SETTINGS, locked: ['llm_provider'] } }))
    renderPage()
    expect(await screen.findByLabelText(/^Provider\s*Set by the environment/)).toBeDisabled()
  })

  it('saves the API key write-only and never shows it', async () => {
    let configured = false
    const { calls } = mockApi(
      routes({
        'GET /settings/credentials': () => [
          { provider: 'anthropic', configured, source: configured ? 'keychain' : 'none' },
        ],
        'PUT /settings/credentials/anthropic': () => {
          configured = true
          return null
        },
      }),
    )
    renderPage()
    const input = await screen.findByLabelText('Anthropic API key')
    expect(input).toHaveAttribute('type', 'password')
    await userEvent.type(input, 'sk-ant-test-0000000000')
    await userEvent.click(screen.getByRole('button', { name: 'Save key' }))
    expect(await screen.findByText('Key saved to Keychain')).toBeInTheDocument()
    expect(input).toHaveValue('')
    expect(screen.getByText('Saved in Keychain')).toBeInTheDocument()
    const put = calls.find((c) => c.method === 'PUT')
    expect(put?.body).toEqual({ api_key: 'sk-ant-test-0000000000' })
  })

  it('confirms before a retention change deletes meetings', async () => {
    const { calls } = mockApi(routes({ 'GET /retention/preview': { audio_files: 2, meetings: 3 } }))
    renderPage()
    await userEvent.selectOptions(
      await screen.findByLabelText('Delete completed meetings after'),
      '30',
    )
    const dialog = await screen.findByRole('dialog', { name: 'Delete old data now?' })
    expect(dialog).toHaveTextContent('3 completed meetings')
    expect(dialog).toHaveTextContent('2 raw audio files')
    expect(patches(calls)).toEqual([])
    const preview = calls.find((c) => c.url.startsWith('/api/retention/preview'))
    expect(preview?.url).toContain('meeting_retention_days=30')
    expect(preview?.url).toContain('audio_retention_days=7')

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(patches(calls)).toEqual([])
    await userEvent.selectOptions(screen.getByLabelText('Delete completed meetings after'), '30')
    await userEvent.click(await screen.findByRole('button', { name: 'Save and delete' }))
    await waitFor(() => expect(patches(calls)).toEqual([{ meeting_retention_days: 30 }]))
  })

  it('saves retention right away when nothing would be deleted', async () => {
    const { calls } = mockApi(routes({ 'GET /retention/preview': { audio_files: 0, meetings: 0 } }))
    renderPage()
    await userEvent.selectOptions(await screen.findByLabelText('Delete raw audio after'), '30')
    await waitFor(() => expect(patches(calls)).toEqual([{ audio_retention_days: 30 }]))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('switches the theme for the whole app', async () => {
    mockApi(routes())
    renderPage()
    await userEvent.click(await screen.findByRole('radio', { name: 'Dark' }))
    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('stenivo.theme')).toBe('dark')
  })

  describe('calendar (M19)', () => {
    it('turning it on saves the setting and asks macOS once', async () => {
      const granted = {
        enabled: true,
        status: 'granted',
        calendars: CALENDARS,
        selected_ids: [],
      }
      const { calls } = mockApi(routes({ 'POST /calendar/access': granted }))
      renderPage()
      const toggle = await screen.findByLabelText(/Show upcoming meetings from Calendar/)
      expect(toggle).not.toBeChecked()
      await userEvent.click(toggle)
      await waitFor(() => expect(patches(calls)).toEqual([{ calendar_enabled: true }]))
      await waitFor(() =>
        expect(calls.filter((c) => c.url === '/api/calendar/access')).toHaveLength(1),
      )
      expect(await screen.findByText('Calendar access is allowed.')).toBeInTheDocument()
      for (const name of ['Work', 'Home', 'Team']) {
        expect(screen.getByRole('checkbox', { name: new RegExp(`^${name}`) })).toBeChecked()
      }
    })

    it('picks calendars; all ticked is saved as "all"', async () => {
      const on = { ...SETTINGS, values: { ...SETTINGS.values, calendar_enabled: true } }
      const { calls } = mockApi(
        routes({
          'GET /settings': on,
          'GET /calendar': {
            enabled: true,
            status: 'granted',
            calendars: CALENDARS,
            selected_ids: [],
          },
          'PATCH /settings': (init: RequestInit | undefined) => ({
            ...on,
            values: { ...on.values, ...(JSON.parse(String(init?.body)) as object) },
          }),
        }),
      )
      renderPage()
      await userEvent.click(await screen.findByRole('checkbox', { name: /^Home/ }))
      await waitFor(() => expect(patches(calls)).toEqual([{ calendar_ids: ['work', 'team'] }]))
      expect(screen.getByRole('checkbox', { name: /^Home/ })).not.toBeChecked()
      await userEvent.click(screen.getByRole('checkbox', { name: /^Team/ }))
      // The last ticked calendar can't be unticked (none would mean all).
      await waitFor(() => expect(screen.getByRole('checkbox', { name: /^Work/ })).toBeDisabled())
      await userEvent.click(screen.getByRole('checkbox', { name: /^Home/ }))
      await waitFor(() => expect(patches(calls).at(-1)).toEqual({ calendar_ids: ['work', 'home'] }))
      await userEvent.click(screen.getByRole('checkbox', { name: /^Team/ }))
      await waitFor(() => expect(patches(calls).at(-1)).toEqual({ calendar_ids: [] }))
    })

    it('explains how to fix a denial and checks again', async () => {
      const on = { ...SETTINGS, values: { ...SETTINGS.values, calendar_enabled: true } }
      const { calls } = mockApi(
        routes({
          'GET /settings': on,
          'GET /calendar': { enabled: true, status: 'denied', calendars: [], selected_ids: [] },
        }),
      )
      renderPage()
      expect(await screen.findByText(/Privacy & Security › Calendars/)).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Check again' }))
      await waitFor(() =>
        expect(calls.filter((c) => c.url === '/api/calendar').length).toBeGreaterThan(1),
      )
      expect(calls.some((c) => c.url === '/api/calendar/access')).toBe(false)
    })
  })

  describe('start reminders (M20)', () => {
    it('is greyed out while the calendar is off', async () => {
      mockApi(routes())
      renderPage()
      const box = await screen.findByRole('checkbox', {
        name: /Remind me to record when a calendar meeting starts/,
      })
      expect(box).toBeChecked()
      expect(box).toBeDisabled()
      expect(screen.getByRole('combobox', { name: 'Remind me' })).toBeDisabled()
    })

    it('turns reminders off and sets the lead time', async () => {
      const on = { ...SETTINGS, values: { ...SETTINGS.values, calendar_enabled: true } }
      const { calls } = mockApi(
        routes({
          'GET /settings': on,
          'GET /calendar': { enabled: true, status: 'granted', calendars: [], selected_ids: [] },
          'PATCH /settings': (init: RequestInit | undefined) => ({
            ...on,
            values: { ...on.values, ...(JSON.parse(String(init?.body)) as object) },
          }),
        }),
      )
      renderPage()
      const lead = await screen.findByRole('combobox', { name: 'Remind me' })
      expect(lead).toHaveValue('1')
      await userEvent.selectOptions(lead, '5 minutes before')
      await waitFor(() => expect(patches(calls)).toEqual([{ reminder_lead_minutes: 5 }]))
      await userEvent.click(
        screen.getByRole('checkbox', {
          name: /Remind me to record when a calendar meeting starts/,
        }),
      )
      await waitFor(() => expect(patches(calls).at(-1)).toEqual({ start_reminders: false }))
    })
  })

  it('has a Connections section that is off by default (M21)', async () => {
    mockApi(routes())
    renderPage()
    expect(await screen.findByRole('heading', { name: 'Connections' })).toBeInTheDocument()
    expect(
      screen.getByRole('checkbox', { name: /Let Claude and other MCP apps read my meetings/ }),
    ).not.toBeChecked()
  })

  it('switches notes to a local model through Ollama (M22)', async () => {
    const { calls } = mockApi(
      routes({
        'GET /llm/ollama/models': {
          url: 'http://127.0.0.1:11434',
          reachable: true,
          models: [{ name: 'qwen3:8b', size_bytes: 5, parameter_size: '8B' }],
          error: null,
        },
      }),
    )
    renderPage()
    await screen.findByRole('option', { name: 'On this Mac (Ollama)' })
    const provider = screen
      .getAllByRole('combobox', { name: 'Provider' })
      .find((el) => el.querySelector('option[value="ollama"]'))!
    expect(screen.getByLabelText('Anthropic API key')).toBeInTheDocument()
    await userEvent.selectOptions(provider, 'ollama')
    await waitFor(() => expect(patches(calls)).toContainEqual({ llm_provider: 'ollama' }))
    expect(await screen.findByText('Ollama is running with 1 model.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Anthropic API key')).not.toBeInTheDocument()
    expect(screen.getByText(/the transcript stays here/)).toBeInTheDocument()
  })
})
