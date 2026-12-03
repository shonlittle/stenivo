import { vi } from 'vitest'

type Handler = (init: RequestInit | undefined, url: string) => unknown

/** Route fetch() by "METHOD /path" prefix; unmatched calls fail the test loudly. */
export function mockApi(routes: Record<string, Handler | object>) {
  const calls: { method: string; url: string; body: unknown }[] = []
  const spy = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined
    calls.push({ method, url, body })
    const key = Object.keys(routes)
      .filter((k) => {
        const [m, path] = k.split(' ')
        return m === method && url.startsWith(`/api${path}`)
      })
      .sort((a, b) => b.length - a.length)[0]
    if (!key) throw new Error(`Unmocked request: ${method} ${url}`)
    const route = routes[key]
    const data = typeof route === 'function' ? (route as Handler)(init, url) : route
    return Response.json(data)
  })
  return { spy, calls }
}

export const APP_INFO = {
  name: 'Stenivo',
  version: '0.1.0',
  processing: {
    transcription_provider: 'local',
    transcription_is_local: true,
    llm_provider: 'anthropic',
    llm_is_local: false,
  },
}

export const DEVICES = {
  devices: [
    {
      index: 0,
      name: 'Built-in Mic',
      input_channels: 1,
      is_default: true,
      suggested_for_system: false,
    },
    {
      index: 3,
      name: 'BlackHole 2ch',
      input_channels: 2,
      is_default: false,
      suggested_for_system: true,
    },
  ],
  default_mic: 'Built-in Mic',
  suggested_system: 'BlackHole 2ch',
}
