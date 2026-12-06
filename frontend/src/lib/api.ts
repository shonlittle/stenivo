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
  const response = await apiResponse(path, init)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

/** Like ``apiFetch`` but returns the raw response (downloads, plain text). */
export async function apiResponse(path: string, init: RequestInit = {}): Promise<Response> {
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
    throw new ApiError(
      0,
      "Can't reach Stenivo. If you closed its window or the Terminal running it, start it again.",
    )
  }

  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`.trim()
    try {
      const body: unknown = await response.json()
      if (body && typeof body === 'object' && 'detail' in body) {
        message = describeDetail(body.detail) ?? message
      }
    } catch {
      // Non-JSON error body: keep the status line.
    }
    throw new ApiError(response.status, message)
  }
  return response
}

/** FastAPI errors: a string, or a list of validation errors. */
function describeDetail(detail: unknown): string | undefined {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length > 0) {
    const first: unknown = detail[0]
    if (first && typeof first === 'object' && 'msg' in first && typeof first.msg === 'string') {
      return first.msg
    }
  }
  return undefined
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
