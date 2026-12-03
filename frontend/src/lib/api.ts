/**
 * Minimal API client for the local Stenivo backend.
 *
 * The backend requires a per-launch session token. In a built app the
 * backend injects it into index.html as <meta name="stenivo-token">; during
 * development scripts/dev.sh passes it as VITE_STENIVO_TOKEN.
 */

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export function sessionToken(): string | undefined {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="stenivo-token"]')
  return meta?.content || import.meta.env.VITE_STENIVO_TOKEN || undefined
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  const token = sessionToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(`/api${path}`, { ...init, headers })
  } catch {
    throw new ApiError(0, 'Cannot reach the Stenivo backend. Is it running?')
  }

  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`.trim()
    try {
      const body: unknown = await response.json()
      if (body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string') {
        message = body.detail
      }
    } catch {
      // Non-JSON error body: keep the status line.
    }
    throw new ApiError(response.status, message)
  }
  return (await response.json()) as T
}

export interface ProcessingInfo {
  transcription_provider: string
  transcription_is_local: boolean
  llm_provider: string
  llm_is_local: boolean
}

export interface AppInfo {
  name: string
  version: string
  processing: ProcessingInfo
}

export const getAppInfo = () => apiFetch<AppInfo>('/info')
