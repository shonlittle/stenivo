import { describe, expect, it, vi } from 'vitest'

import { ApiError, apiFetch, sessionToken } from './api'

function setMetaToken(token: string) {
  const meta = document.createElement('meta')
  meta.name = 'stenivo-token'
  meta.content = token
  document.head.appendChild(meta)
}

function mockFetch(response: Response | Error) {
  return vi
    .spyOn(globalThis, 'fetch')
    .mockImplementation(() =>
      response instanceof Error ? Promise.reject(response) : Promise.resolve(response),
    )
}

describe('sessionToken', () => {
  it('reads the token the backend injects into index.html', () => {
    setMetaToken('from-meta')
    expect(sessionToken()).toBe('from-meta')
  })

  it('falls back to the dev env token', () => {
    vi.stubEnv('VITE_STENIVO_TOKEN', 'from-env')
    expect(sessionToken()).toBe('from-env')
    vi.unstubAllEnvs()
  })
})

describe('apiFetch', () => {
  it('prefixes /api and sends the bearer token', async () => {
    setMetaToken('tkn')
    const fetchSpy = mockFetch(Response.json({ ok: true }))

    await expect(apiFetch('/info')).resolves.toEqual({ ok: true })

    const [url, init] = fetchSpy.mock.calls[0] ?? []
    expect(url).toBe('/api/info')
    expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer tkn')
  })

  it('sets JSON content type when sending a body', async () => {
    const fetchSpy = mockFetch(Response.json({}))
    await apiFetch('/x', { method: 'POST', body: '{}' })
    expect(new Headers(fetchSpy.mock.calls[0]?.[1]?.headers).get('Content-Type')).toBe(
      'application/json',
    )
  })

  it('surfaces the backend detail message', async () => {
    mockFetch(Response.json({ detail: 'Missing or invalid session token' }, { status: 401 }))
    const error = await apiFetch('/info').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 401, message: 'Missing or invalid session token' })
  })

  it('falls back to the status line for non-JSON errors', async () => {
    mockFetch(new Response('boom', { status: 502, statusText: 'Bad Gateway' }))
    await expect(apiFetch('/info')).rejects.toMatchObject({
      status: 502,
      message: '502 Bad Gateway',
    })
  })

  it('reports an unreachable backend', async () => {
    mockFetch(new TypeError('Failed to fetch'))
    await expect(apiFetch('/info')).rejects.toMatchObject({ status: 0 })
  })
})
