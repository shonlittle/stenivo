import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'

import { toLocalInput } from '../lib/imports'
import { APP_INFO, SETTINGS, mockApi } from '../test/api'
import { ImportPage } from './ImportPage'

const READY = { provider: 'x', is_local: true, model: 'base', state: 'ready', message: null }
const UPLOADED = {
  upload_id: 'u1',
  title: 'Budget call',
  recorded_at: '2026-12-01T09:30:00Z',
  duration_ms: 45 * 60_000,
  notice: null,
}
const ROUTES = {
  'GET /info': APP_INFO,
  'GET /settings': SETTINGS,
  'GET /transcription': READY,
  'GET /voices': READY,
  'GET /imports': () => Response.json(null),
  'POST /imports/file': UPLOADED,
  'DELETE /imports/file/u1': () => new Response(null, { status: 204 }),
  'POST /imports': { id: 'm1' },
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/meetings/import']}>
        <Routes>
          <Route path="/meetings/import" element={<ImportPage />} />
          <Route path="/meetings/:id" element={<p>meeting page</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const file = (name = 'Büro call.m4a') =>
  new File(['sound'], name, { lastModified: new Date(2026, 10, 5, 14, 0).getTime() })

describe('ImportPage', () => {
  it('fills the form from the file and imports it', async () => {
    const { spy, calls } = mockApi(ROUTES)
    renderPage()
    expect(screen.queryByRole('button', { name: 'Import' })).not.toBeInTheDocument()
    await userEvent.upload(screen.getByLabelText('Recording file'), file())

    expect(await screen.findByText(/45 min of sound/)).toBeInTheDocument()
    const sent = spy.mock.calls.find(([url]) => url === '/api/imports/file')?.[1]
    expect(new Headers(sent?.headers).get('X-File-Name')).toBe('B%C3%BCro%20call.m4a')
    expect(sent?.body).toBeInstanceOf(File)
    expect(screen.getByLabelText('Recorded on')).toHaveValue(
      toLocalInput(new Date(UPLOADED.recorded_at)),
    )

    await userEvent.clear(screen.getByLabelText('Title'))
    await userEvent.type(screen.getByLabelText('Title'), 'Budget')
    await userEvent.type(screen.getByLabelText('Participants'), 'Ana, Bo')
    await userEvent.selectOptions(screen.getByLabelText('How many people talk?'), '2')
    await userEvent.click(screen.getByRole('button', { name: 'Import' }))
    expect(await screen.findByText('meeting page')).toBeInTheDocument()
    expect(calls.find((c) => c.method === 'POST' && c.url === '/api/imports')?.body).toEqual({
      upload_id: 'u1',
      title: 'Budget',
      recorded_at: '2026-12-01T09:30:00.000Z',
      meeting_type: 'general',
      participants: [{ display_name: 'Ana' }, { display_name: 'Bo' }],
      expected_speakers: 2,
    })
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  })

  it('takes a dropped file, and its last change when it has no date', async () => {
    mockApi({
      ...ROUTES,
      'POST /imports/file': { ...UPLOADED, recorded_at: null, notice: 'Only 20 of 45 minutes…' },
    })
    renderPage()
    fireEvent.drop(screen.getByTestId('drop-area'), { dataTransfer: { files: [file()] } })
    expect(await screen.findByLabelText('Recorded on')).toHaveValue('2026-11-05T14:00')
    expect(screen.getByRole('alert')).toHaveTextContent('Only 20 of 45 minutes')
    expect(screen.getByText(/last changed/)).toBeInTheDocument()
  })

  it('refuses several files at once and shows why a file was refused', async () => {
    const { calls } = mockApi({
      ...ROUTES,
      'POST /imports/file': () =>
        Response.json({ detail: 'No speech was found in this file.' }, { status: 422 }),
    })
    renderPage()
    const area = screen.getByTestId('drop-area')
    fireEvent.drop(area, { dataTransfer: { files: [file(), file('b.m4a')] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('one file at a time')
    expect(calls.some((c) => c.method === 'POST')).toBe(false)
    fireEvent.drop(area, { dataTransfer: { files: [file()] } })
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('No speech was found'))
    expect(screen.queryByRole('button', { name: 'Import' })).not.toBeInTheDocument()
  })

  it('drops the uploaded copy when the user leaves', async () => {
    const { calls } = mockApi(ROUTES)
    const page = renderPage()
    await userEvent.upload(screen.getByLabelText('Recording file'), file())
    await screen.findByText(/45 min of sound/)
    page.unmount()
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.url === '/api/imports/file/u1')).toBe(
        true,
      ),
    )
  })

  it('points to an import that is already running', async () => {
    mockApi({
      ...ROUTES,
      'GET /imports': {
        meeting_id: 'm9',
        progress: {
          state: 'running',
          position_ms: 1,
          duration_ms: 10,
          seconds_left: null,
          message: null,
        },
      },
    })
    renderPage()
    expect(await screen.findByRole('link', { name: 'See how far it is' })).toHaveAttribute(
      'href',
      '/meetings/m9',
    )
    await userEvent.upload(screen.getByLabelText('Recording file'), file())
    expect(await screen.findByRole('button', { name: 'Import' })).toBeDisabled()
  })
})
