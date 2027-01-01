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
  /** Set for accounts without a School 21 login, whose School 21 fields are empty. It grants no rights. */
  account_type?: 'adm' | 'sup' | null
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
  /** What the QR on the card leads to; `url` is null while the profile is not published. */
  public_profile: { enabled: boolean; url: string | null }
  card: null | { student_id: string; document: string; spic: string; issued_at?: string }
  accounts: { id: string; nickname: string; main: boolean }[]
  devices: { id: string; label: string; current: boolean; last_seen: string; place?: string }[]
  grants_available: boolean
  grants: Grant[]
  signed_in?: Grant[]
  face_enrolled?: boolean
  /** True only until a first-time student finishes or skips the welcome steps. */
  onboarding?: boolean
  /** Passkeys that still work; 0 where they are not set up. */
  passkeys?: number
  /** Null until the student chooses one. */
  language?: Locale | null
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
  status: 'pending' | 'ready' | 'second_factor' | 'confirm' | 'rejected' | 'approve' | 'waiting'
  id?: string
  demo_code?: string
  /** The number to tap in Telegram. */
  number?: number
  /** After a sign-in that began in Telegram: whether that Telegram is now connected. */
  telegram?: 'offer' | 'linked' | 'other_linked' | 'not_linked'
  telegram_username?: string | null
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

type ConfirmIdentity = (action?: string) => Promise<boolean>
let confirmIdentity: ConfirmIdentity | undefined

/** Sets who asks the student for a fresh proof; returns how to take it back. */
export function onConfirmIdentity(ask: ConfirmIdentity) {
  confirmIdentity = ask
  return () => { if (confirmIdentity === ask) confirmIdentity = undefined }
}

/** An action that needs a recent proof waits for it and then goes on, so its form keeps what was typed. */
export function api<T = unknown>(path: string, method: 'GET' | Method = 'GET', data?: unknown, account?: string): Promise<T> {
  return confirmed(async () => await (await request(path, method, data, account)).json().catch(() => null) as T)
}

/** A file made for this request, with the headers that describe it. */
export function apiFile(path: string, account?: string): Promise<{ blob: Blob; headers: Headers }> {
  return confirmed(async () => {
    const response = await request(path, 'POST', undefined, account)
    return { blob: await response.blob(), headers: response.headers }
  })
}

async function confirmed<T>(send: () => Promise<T>): Promise<T> {
  try {
    return await send()
  } catch (error) {
    if (!(error instanceof RequestError && error.status === 428) || !await confirmIdentity?.(error.body?.action as string | undefined)) throw error
    try {
      return await send()
    } catch (repeated) {
      // The proof itself can start the short pause between two passkey requests from one address.
      const pause = repeated instanceof RequestError && repeated.status === 429 ? Number(repeated.body?.retry_after) : 0
      if (!(pause > 0 && pause <= 5)) throw repeated
      await new Promise(resolve => setTimeout(resolve, pause * 1000))
      return send()
    }
  }
}

async function request(path: string, method: 'GET' | Method, data?: unknown, account?: string): Promise<Response> {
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
  if (!response.ok) {
    const result = await response.json().catch(() => null)
    if (response.status === 401 && !refusedProofs.has(path)) globalThis.window?.dispatchEvent(new Event(sessionEnded))
    // Errors are {code, message}; older endpoints still send {detail}.
    const problem = typeof result?.detail === 'object' && result.detail ? result.detail : result
    const code = typeof problem?.code === 'string' ? problem.code : undefined
    const text = code && Object.hasOwn(errorCodes, code) ? errorCodes[code]
      : [problem?.message, result?.detail].find(value => typeof value === 'string')
    throw new RequestError(response.status, text ?? 'Request failed. Please try again.', code, result ?? undefined)
  }
  return response
}

/** Here 401 also means a refused Telegram proof, not an ended session. */
const refusedProofs = new Set(['/login', '/me/reauth/telegram'])

/** Sent when the portal session is gone, so one place can offer to sign in again. */
export const sessionEnded = '21id:session-ended'

export const nicknamePattern = '[A-Za-z]{1,8}'

export async function waitForSignIn(id: string, result: AuthStatus, signal: AbortSignal) {
  for (let attempt = 0; result.status === 'pending' && !signal.aborted; attempt += 1) {
    if (attempt === 60) throw new Error('The sign-in request expired. Start again for a new request.')
    await new Promise(resolve => window.setTimeout(resolve, 1600))
    if (!signal.aborted) result = await api<AuthStatus>('/email/status', 'POST', { id })
  }
  return result
}
