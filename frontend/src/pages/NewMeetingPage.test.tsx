import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'

import { APP_INFO, DEVICES, SETTINGS, TEMPLATES, UPCOMING, mockApi } from '../test/api'
import { NewMeetingPage } from './NewMeetingPage'

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/meetings/new']}>
        <Routes>
          <Route path="/meetings/new" element={<NewMeetingPage />} />
          <Route path="/meetings/:id/live" element={<p>live page</p>} />
          <Route path="/meetings/:id" element={<p>draft page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const READY = {
  provider: 'faster-whisper',
  is_local: true,
  model: 'base',
  state: 'ready',
  message: null,
}

describe('NewMeetingPage', () => {
  it('creates and starts a meeting only after the consent reminder', async () => {
    const { calls } = mockApi({
      'GET /info': APP_INFO,
      'GET /devices': DEVICES,
      'GET /transcription': READY,
      'POST /meetings': { id: 'm1' },
      'POST /meetings/m1/session/start': { status: 'recording' },
    })
    renderPage()
    await screen.findByDisplayValue('Built-in Mic (default)')
    await userEvent.type(screen.getByLabelText('Title'), 'Planning')
    await userEvent.type(screen.getByLabelText('Participants'), 'Ana, Ben')
    await userEvent.click(screen.getByRole('button', { name: 'Start recording' }))

    const dialog = screen.getByRole('dialog', { name: 'Before you record' })
    const confirm = screen.getAllByRole('button', { name: 'Start recording' }).at(-1)!
    expect(confirm).toBeDisabled()
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    expect(dialog).toHaveTextContent('transcribed on this Mac')

    await userEvent.click(screen.getByLabelText(/participants know/i))
    await userEvent.click(confirm)

    expect(await screen.findByText('live page')).toBeInTheDocument()
    const create = calls.find((c) => c.method === 'POST' && c.url === '/api/meetings')
    expect(create?.body).toEqual({
      title: 'Planning',
      meeting_type: 'general',
      mode: 'virtual',
      participants: [{ display_name: 'Ana' }, { display_name: 'Ben' }],
    })
    const start = calls.find((c) => c.url.endsWith('/session/start'))
    expect(start?.body).toEqual({ mic_device: 'Built-in Mic', system_device: 'BlackHole 2ch' })
  })

  it('saves a meeting for later without recording or asking for consent', async () => {
    const { calls } = mockApi({
      'GET /info': APP_INFO,
      'GET /devices': DEVICES,
      'GET /transcription': READY,
      'POST /meetings': { id: 'm1' },
    })
    renderPage()
    await screen.findByDisplayValue('Built-in Mic (default)')
    await userEvent.type(screen.getByLabelText('Title'), 'Dana catch-up')
    await userEvent.type(screen.getByLabelText('Participants'), 'Dana Reyes')
    await userEvent.click(screen.getByRole('button', { name: 'Save for later' }))

    expect(await screen.findByText('draft page')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(calls.some((c) => c.url.endsWith('/session/start'))).toBe(false)
    const create = calls.find((c) => c.method === 'POST' && c.url === '/api/meetings')
    expect(create?.body).toEqual({
      title: 'Dana catch-up',
      meeting_type: 'general',
      mode: 'virtual',
      participants: [{ display_name: 'Dana Reyes' }],
    })
  })

  it('records call audio from This Mac when BlackHole is not needed', async () => {
    const { calls } = mockApi({
      'GET /info': APP_INFO,
      'GET /devices': { ...DEVICES, suggested_system: 'This Mac', system_tap: 'This Mac' },
      'GET /transcription': READY,
      'POST /meetings': { id: 'm1' },
      'POST /meetings/m1/session/start': { status: 'recording' },
    })
    renderPage()
    expect(
      await screen.findByDisplayValue('This Mac — no BlackHole needed (recommended)'),
    ).toBeInTheDocument()
    const system = within(screen.getByLabelText('System audio'))
    expect(system.getByRole('option', { name: 'BlackHole 2ch' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Start recording' }))
    await userEvent.click(screen.getByLabelText(/participants know/i))
    await userEvent.click(screen.getAllByRole('button', { name: 'Start recording' }).at(-1)!)
    await screen.findByText('live page')
    const start = calls.find((c) => c.url.endsWith('/session/start'))
    expect(start?.body).toEqual({ mic_device: 'Built-in Mic', system_device: 'This Mac' })
  })

  it('asks only for the devices the mode needs', async () => {
    mockApi({ 'GET /info': APP_INFO, 'GET /devices': DEVICES, 'GET /transcription': READY })
    renderPage()
    await screen.findByLabelText('System audio')
    await userEvent.click(screen.getByText('In person'))
    expect(screen.queryByLabelText('System audio')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Microphone')).toBeInTheDocument()
    await userEvent.click(screen.getByText('System audio', { selector: 'span' }))
    expect(screen.queryByLabelText('Microphone')).not.toBeInTheDocument()
  })

  it('in person, asks how many people will talk and passes it on', async () => {
    const { calls } = mockApi({
      'GET /info': APP_INFO,
      'GET /devices': DEVICES,
      'GET /settings': SETTINGS,
      'GET /transcription': READY,
      'GET /transcription/voices': { ...READY, provider: 'sherpa-onnx', state: 'missing' },
      'POST /meetings': { id: 'm1' },
      'POST /meetings/m1/session/start': { status: 'recording' },
    })
    renderPage()
    await screen.findByDisplayValue('Built-in Mic (default)')
    expect(screen.queryByLabelText('How many people will talk?')).not.toBeInTheDocument()
    await userEvent.click(screen.getByText('In person'))
    expect(await screen.findByRole('button', { name: /download voice model/i })).toBeInTheDocument()
    await userEvent.selectOptions(screen.getByLabelText('How many people will talk?'), '2')
    await userEvent.click(screen.getByRole('button', { name: 'Start recording' }))
    await userEvent.click(screen.getByLabelText(/participants know/i))
    await userEvent.click(screen.getAllByRole('button', { name: 'Start recording' }).at(-1)!)
    expect(await screen.findByText('live page')).toBeInTheDocument()
    const start = calls.find((c) => c.url.endsWith('/session/start'))
    expect(start?.body).toEqual({ mic_device: 'Built-in Mic', expected_speakers: 2 })
  })

  it('offers the speech model download when it is missing', async () => {
    const { calls } = mockApi({
      'GET /info': APP_INFO,
      'GET /devices': DEVICES,
      'GET /transcription': { ...READY, state: 'missing' },
      'POST /transcription/prepare': { ...READY, state: 'downloading' },
    })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: /download speech model/i }))
    await waitFor(() =>
      expect(calls.some((c) => c.url === '/api/transcription/prepare')).toBe(true),
    )
  })

  it('shows the template the type picks and lets you choose another', async () => {
    const { calls } = mockApi({
      'GET /info': APP_INFO,
      'GET /devices': DEVICES,
      'GET /settings': SETTINGS,
      'GET /templates': TEMPLATES,
      'GET /transcription': READY,
      'POST /meetings': { id: 'm1' },
      'POST /meetings/m1/session/start': { status: 'recording' },
    })
    renderPage()
    const choice = await screen.findByTestId('template-choice')
    expect(await within(choice).findByText('General meeting')).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Type'), 'job_interview')
    expect(within(choice).getByText('Job interview')).toBeInTheDocument()
    expect(choice).toHaveTextContent('Strengths shown · Concerns')

    await userEvent.click(within(choice).getByRole('button', { name: 'Change' }))
    await userEvent.selectOptions(within(choice).getByLabelText('Template'), 'standup')
    expect(choice).toHaveTextContent('Yesterday / today · Blockers')

    await userEvent.click(screen.getByRole('button', { name: 'Start recording' }))
    await userEvent.click(screen.getByLabelText(/participants know/i))
    await userEvent.click(screen.getAllByRole('button', { name: 'Start recording' }).at(-1)!)
    expect(await screen.findByText('live page')).toBeInTheDocument()
    const create = calls.find((c) => c.method === 'POST' && c.url === '/api/meetings')
    expect(create?.body).toMatchObject({ meeting_type: 'job_interview', template_id: 'standup' })
  })

  it('a new type replaces a template you picked', async () => {
    mockApi({
      'GET /info': APP_INFO,
      'GET /devices': DEVICES,
      'GET /settings': SETTINGS,
      'GET /templates': TEMPLATES,
      'GET /transcription': READY,
    })
    renderPage()
    const choice = await screen.findByTestId('template-choice')
    await within(choice).findByText('General meeting')
    await userEvent.click(within(choice).getByRole('button', { name: 'Change' }))
    await userEvent.selectOptions(within(choice).getByLabelText('Template'), 'job_interview')
    await userEvent.selectOptions(screen.getByLabelText('Type'), 'standup')
    expect(within(choice).getByText('Stand-up')).toBeInTheDocument()
  })

  describe('upcoming meetings from the calendar (M19)', () => {
    const CALENDAR_ON = { ...SETTINGS, values: { ...SETTINGS.values, calendar_enabled: true } }

    it('lists nothing and asks nothing while the calendar is off', async () => {
      const { calls } = mockApi({
        'GET /info': APP_INFO,
        'GET /devices': DEVICES,
        'GET /settings': SETTINGS,
        'GET /transcription': READY,
      })
      renderPage()
      await screen.findByDisplayValue('Built-in Mic (default)')
      expect(screen.queryByRole('heading', { name: 'Upcoming' })).not.toBeInTheDocument()
      expect(calls.some((c) => c.url.includes('/calendar'))).toBe(false)
    })

    it('picking an event fills the form and saves it with emails and the schedule', async () => {
      const { calls } = mockApi({
        'GET /info': APP_INFO,
        'GET /devices': DEVICES,
        'GET /settings': CALENDAR_ON,
        'GET /transcription': READY,
        'GET /calendar/upcoming': UPCOMING,
        'POST /meetings': { id: 'm1' },
      })
      renderPage()
      expect(await screen.findByRole('heading', { name: 'Upcoming' })).toBeInTheDocument()
      expect(screen.getByText('Happening now')).toBeInTheDocument()
      expect(screen.getByText('Tomorrow')).toBeInTheDocument()
      expect(screen.queryByText('Later today')).not.toBeInTheDocument()
      const sync = screen.getByRole('button', { name: /Zephyrcast weekly sync/ })
      expect(within(sync).getByText('2 people')).toBeInTheDocument()
      expect(within(sync).getByLabelText('Has a video link')).toBeInTheDocument()

      await userEvent.click(sync)
      expect(sync).toHaveAttribute('aria-pressed', 'true')
      expect(screen.getByLabelText('Title')).toHaveValue('Zephyrcast weekly sync')
      expect(screen.getByLabelText('Participants')).toHaveValue('Ada Park, Ravi Shah, Me')
      expect(screen.getByRole('status')).toHaveTextContent('From your calendar:')

      // The user drops someone; the rest keep their emails.
      await userEvent.clear(screen.getByLabelText('Participants'))
      await userEvent.type(screen.getByLabelText('Participants'), 'Ada Park, Me, Lee')
      await userEvent.click(screen.getByRole('button', { name: 'Save for later' }))
      await screen.findByText('draft page')
      const create = calls.find((c) => c.method === 'POST' && c.url === '/api/meetings')
      expect(create?.body).toEqual({
        title: 'Zephyrcast weekly sync',
        meeting_type: 'general',
        mode: 'virtual',
        participants: [
          { display_name: 'Ada Park', email: 'ada@example.com' },
          { display_name: 'Me' },
          { display_name: 'Lee' },
        ],
        event: {
          event_id: 'sync@1',
          start: '2026-12-19T17:50:00Z',
          end: '2026-12-19T18:20:00Z',
          join_url: 'https://zoom.us/j/5550100?pwd=demo',
        },
      })
    })

    it('clear forgets the event', async () => {
      const { calls } = mockApi({
        'GET /info': APP_INFO,
        'GET /devices': DEVICES,
        'GET /settings': CALENDAR_ON,
        'GET /transcription': READY,
        'GET /calendar/upcoming': UPCOMING,
        'POST /meetings': { id: 'm1' },
      })
      renderPage()
      await userEvent.click(await screen.findByRole('button', { name: /Pricing review/ }))
      await userEvent.click(screen.getByRole('button', { name: 'Clear' }))
      expect(screen.getByLabelText('Title')).toHaveValue('')
      expect(screen.queryByText(/From your calendar/)).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Save for later' }))
      await screen.findByText('draft page')
      const create = calls.find((c) => c.method === 'POST' && c.url === '/api/meetings')
      expect(create?.body).not.toHaveProperty('event')
    })

    it('says how to allow access when macOS has not', async () => {
      mockApi({
        'GET /info': APP_INFO,
        'GET /devices': DEVICES,
        'GET /settings': CALENDAR_ON,
        'GET /transcription': READY,
        'GET /calendar/upcoming': { events: [], reason: 'denied' },
      })
      renderPage()
      expect(await screen.findByText(/Calendar access is turned off/)).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Calendar settings' })).toHaveAttribute(
        'href',
        '/settings#calendar',
      )
    })

    it('says when the day is free', async () => {
      mockApi({
        'GET /info': APP_INFO,
        'GET /devices': DEVICES,
        'GET /settings': CALENDAR_ON,
        'GET /transcription': READY,
        'GET /calendar/upcoming': { events: [], reason: null },
      })
      renderPage()
      expect(await screen.findByText(/Nothing else on your calendar/)).toBeInTheDocument()
    })
  })

  describe('one app (M23)', () => {
    const TAP = { ...DEVICES, system_tap: 'This Mac', suggested_system: 'This Mac' }
    const app = (bundle_id: string, name: string, uses_microphone = false) => ({
      bundle_id,
      name,
      uses_microphone,
      playing: false,
    })
    const ZOOM = { bundle_id: 'us.zoom.xos', name: 'Zoom' }
    const APPS = {
      apps: [app('us.zoom.xos', 'Zoom', true), app('com.google.Chrome', 'Google Chrome')],
      error: null,
    }
    const setup = (audio_app: typeof ZOOM | null, apps: object = APPS) =>
      mockApi({
        'GET /info': APP_INFO,
        'GET /devices': TAP,
        'GET /devices/audio-apps': apps,
        'GET /settings': { ...SETTINGS, values: { ...SETTINGS.values, audio_app } },
        'GET /transcription': READY,
        'POST /meetings': { id: 'm1' },
        'POST /meetings/m1/session/start': { status: 'recording' },
      })
    const begin = async (calls: { url: string; body: unknown }[]) => {
      await userEvent.click(screen.getByRole('button', { name: 'Start recording' }))
      await userEvent.click(screen.getByLabelText(/participants know/i))
      await userEvent.click(screen.getAllByRole('button', { name: 'Start recording' }).at(-1)!)
      await screen.findByText('live page')
      return calls.find((c) => c.url.endsWith('/session/start'))?.body as { system_app?: string }
    }

    it('records everything unless an app is picked', async () => {
      const { calls } = setup(null)
      renderPage()
      const select = await screen.findByLabelText('Record sound from')
      expect(select).toHaveValue('')
      await within(select).findByRole('option', { name: 'Zoom (using the microphone)' })
      await userEvent.selectOptions(select, 'com.google.Chrome')
      expect(screen.getByText(/every tab is recorded/)).toBeInTheDocument()
      expect((await begin(calls)).system_app).toBe('com.google.Chrome')
    })

    it('preselects last time\u2019s app and lets everything win', async () => {
      const { calls } = setup(ZOOM)
      renderPage()
      const select = await screen.findByLabelText('Record sound from')
      await waitFor(() => expect(select).toHaveValue('us.zoom.xos'))
      await userEvent.selectOptions(select, '')
      expect((await begin(calls)).system_app).toBe('')
    })

    it('says so when last time\u2019s app is not using audio, without forgetting it', async () => {
      const { calls } = setup(ZOOM, { apps: [], error: null })
      renderPage()
      expect(await screen.findByText(/Zoom isn't using audio right now/)).toBeInTheDocument()
      expect(screen.getByLabelText('Record sound from')).toHaveValue('')
      expect(await begin(calls)).not.toHaveProperty('system_app')
    })

    it('is only offered with This Mac', async () => {
      setup(null)
      renderPage()
      await screen.findByLabelText('Record sound from')
      await userEvent.selectOptions(screen.getByLabelText('System audio'), 'BlackHole 2ch')
      expect(screen.queryByLabelText('Record sound from')).not.toBeInTheDocument()
      await userEvent.selectOptions(screen.getByLabelText('System audio'), 'This Mac')
      await userEvent.click(screen.getByLabelText(/In person/))
      expect(screen.queryByLabelText('Record sound from')).not.toBeInTheDocument()
    })
  })
})
