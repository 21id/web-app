import { errorCodes } from './locales/errors'
import type { Locale } from './i18n'

export interface Application {
  id: string
  name: string
  description: string
  url: string
  domain: string
  redirect_uri: string
  scopes: string[]
  hosting: boolean
  subdomain: string
  status: string
  client_id: string
  test_client_id?: string
  icon_url?: string
  testers?: { nickname: string; status: string }[]
}

interface Grant {
  client_id: string
  name: string
  scopes: string[]
  devices?: string[]
}

export interface Student {
  global_admin?: boolean
  id: string
  nickname: string
  name: string
  surname: string
  school_name?: string
  school_surname?: string
  phone_number: string
  isic: string
  photo_url: string
  campus: string
  wave: string
  tribe_logo: string
  tribe_name?: string
  communities: string[]
  card: null | { student_id: string; document: string; spic: string; issued_at?: string }
  accounts: { id: string; nickname: string; main: boolean }[]
  devices: { id: string; label: string; current: boolean; last_seen: string }[]
  grants_available: boolean
  grants: Grant[]
  signed_in?: Grant[]
  face_enrolled?: boolean
  language?: Locale
  telegram_linked?: boolean
  apps: Application[]
}

export interface WebConfig {
  bot_username: string
  telegram_bot_id?: number | string | null
  face_available?: boolean
  face_practice?: boolean
  hardware?: boolean
  /** False when no card reader is set up; an older server says nothing. */
  hardware_cards?: boolean
}

export interface AuthStatus {
  status: 'pending' | 'ready' | 'second_factor' | 'confirm' | 'rejected'
  id?: string
  demo_code?: string
}

export interface QrPreview {
  purpose?: string
  name: string
  domain: string
  scopes: string[]
  expires_at: string
  secure: boolean
}

export class RequestError extends Error {
  constructor(public status: number, message: string, public code?: string, public body?: Record<string, unknown>) {
    super(message)
  }
}

export type Method = 'POST' | 'PATCH' | 'DELETE' | 'PUT'
export type Save = (path: string, method: Method, body?: unknown) => Promise<boolean>

export async function api<T = unknown>(path: string, method: 'GET' | Method = 'GET', data?: unknown, account?: string): Promise<T> {
  const headers = new Headers()
  const multipart = data instanceof FormData
  if (method !== 'GET') headers.set('X-21ID', '1')
  if (account && path !== '/login') headers.set('X-21ID-Account', account)
  if (!multipart && data !== undefined) headers.set('Content-Type', 'application/json')
  if (path !== '/login' && path !== '/config' && !path.startsWith('/p/')) {
    const launch = globalThis.window?.Telegram?.WebApp?.initData
    if (launch) headers.set('X-21ID-Launch', new URLSearchParams(launch).get('hash') || '')
  }
  const response = await fetch(`/api${path}`, {
    method,
    cache: 'no-store',
    headers,
    body: multipart ? data : JSON.stringify(data),
  })
  const result = await response.json().catch(() => null)
  if (!response.ok) {
    // Errors are {code, message}; older endpoints still send {detail}.
    const problem = typeof result?.detail === 'object' && result.detail ? result.detail : result
    const code = typeof problem?.code === 'string' ? problem.code : undefined
    const text = code && Object.hasOwn(errorCodes, code) ? errorCodes[code]
      : [problem?.message, result?.detail].find(value => typeof value === 'string')
    throw new RequestError(response.status, text ?? 'Request failed. Please try again.', code, result ?? undefined)
  }
  return result
}

export const nicknamePattern = '[A-Za-z]{1,8}'

export async function waitForSignIn(id: string, result: AuthStatus, signal: AbortSignal) {
  for (let attempt = 0; result.status === 'pending' && !signal.aborted; attempt += 1) {
    if (attempt === 60) throw new Error('The sign-in request expired. Start again for a new request.')
    await new Promise(resolve => window.setTimeout(resolve, 1600))
    if (!signal.aborted) result = await api<AuthStatus>('/email/status', 'POST', { id })
  }
}
