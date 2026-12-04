import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ExportMenu } from './ExportMenu'

function respond(body: string, headers: Record<string, string> = {}) {
  return vi.fn().mockResolvedValue(new Response(body, { status: 200, headers }))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ExportMenu', () => {
  it('downloads the chosen format with the server-given filename', async () => {
    const fetchMock = respond('# Weekly sync\n', {
      'Content-Disposition': 'attachment; filename="2026-12-03-weekly-sync.md"',
    })
    vi.stubGlobal('fetch', fetchMock)
    const save = vi.fn()
    render(<ExportMenu meetingId="m1" save={save} />)

    await userEvent.click(screen.getByRole('button', { name: /export/i }))
    expect(screen.getByRole('menu', { name: 'Export' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Markdown (.md)' }))

    expect(fetchMock).toHaveBeenCalledWith('/api/meetings/m1/export?format=md', expect.anything())
    expect(save).toHaveBeenCalledOnce()
    const [filename, blob] = save.mock.calls[0] as [string, Blob]
    expect(filename).toBe('2026-12-03-weekly-sync.md')
    expect(await blob.text()).toBe('# Weekly sync\n')
    expect(await screen.findByRole('status')).toHaveTextContent('Exported')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('copies the summary without the transcript', async () => {
    const fetchMock = respond('# Weekly sync\n\n## Summary\n')
    vi.stubGlobal('fetch', fetchMock)
    const copy = vi.fn().mockResolvedValue(undefined)
    render(<ExportMenu meetingId="m1" copy={copy} />)

    await userEvent.click(screen.getByRole('button', { name: /export/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Copy summary' }))

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/meetings/m1/export?format=md&summary_only=true',
      expect.anything(),
    )
    expect(copy).toHaveBeenCalledWith('# Weekly sync\n\n## Summary\n')
    expect(await screen.findByRole('status')).toHaveTextContent('Summary copied')
  })

  it('reports a failed export and closes on Escape', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          new Response(JSON.stringify({ detail: 'Meeting not found' }), { status: 404 }),
        ),
    )
    render(<ExportMenu meetingId="gone" save={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: /export/i }))
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /export/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'JSON (.json)' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Meeting not found')
  })
})
