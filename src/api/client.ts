import type { ApiFailure, Json } from '../types'

const baseUrl = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const timeoutMs = 60_000

export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(new DOMException('Request timed out', 'TimeoutError')), timeoutMs)
  const forwardAbort = () => controller.abort(options.signal?.reason)
  options.signal?.addEventListener('abort', forwardAbort, { once: true })
  if (options.signal?.aborted) forwardAbort()
  try {
    const response = await fetch(`${baseUrl}${path}`, {
      ...options,
      signal: controller.signal,
      headers: options.body instanceof FormData
        ? options.headers
        : { Accept: 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...options.headers },
    })
    const body = response.status === 204 ? null : await response.json().catch(() => null)
    if (!response.ok) {
      const detail = (body as { detail?: unknown } | null)?.detail
      const error = new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`) as ApiFailure
      error.status = response.status
      error.details = detail
      throw error
    }
    return body as T
  } catch (error) {
    if (controller.signal.aborted && !(error instanceof Error && error.name === 'AbortError')) {
      const timeout = controller.signal.reason instanceof DOMException && controller.signal.reason.name === 'TimeoutError'
      throw new Error(timeout ? 'The service took too long to respond. Try again.' : 'Request was cancelled.')
    }
    if (error instanceof TypeError) throw new Error(`Cannot reach the local API at ${baseUrl}. Start the backend and check its address.`)
    throw error
  } finally {
    window.clearTimeout(timer)
    options.signal?.removeEventListener('abort', forwardAbort)
  }
}

export const post = <T>(path: string, data: unknown, signal?: AbortSignal) =>
  request<T>(path, { method: 'POST', body: JSON.stringify(data), signal })
export const put = <T>(path: string, data: unknown, signal?: AbortSignal) =>
  request<T>(path, { method: 'PUT', body: JSON.stringify(data), signal })

export async function upload<T>(path: string, data: FormData, signal?: AbortSignal) {
  return request<T>(path, { method: 'POST', body: data, signal })
}

export function jsonSafe(value: unknown): Json {
  return JSON.parse(JSON.stringify(value)) as Json
}
