import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { arrivedAt, leaveSignedOut, pendingPage, rememberPage, returnTo, signedInAs } from './signin-return'

const series = '/physical?series=s1'
const at = (address: string) => new URL(address, 'https://21id.test') as unknown as Location
let store: Storage

beforeEach(() => {
  const values = new Map<string, string>()
  store = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => void values.set(key, value),
    removeItem: (key: string) => void values.delete(key),
  } as Storage
  vi.useFakeTimers({ now: Date.parse('2026-01-01T10:00:00Z') })
})
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals() })

describe('the page to open after signing in', () => {
  it('is still there when the start of the app runs twice', () => {
    returnTo(series, store)
    expect(pendingPage('a', store)).toBe(series)
    expect(pendingPage('a', store)).toBe(series)
  })

  it('survives a reload before the navigation finished', () => {
    returnTo(series, store)
    expect(pendingPage('a', store)).toBe(series)
    arrivedAt('/', store)
    expect(pendingPage('a', store)).toBe(series)
  })

  it('survives a moment without a session on the start page', () => {
    returnTo(series, store)
    rememberPage(at('/'), store)
    expect(pendingPage('a', store)).toBe(series)
  })

  it('is forgotten once the app is on it', () => {
    returnTo(series, store)
    arrivedAt(series, store)
    expect(pendingPage('a', store)).toBeUndefined()
  })

  it('expires, so it cannot take over a later visit', () => {
    returnTo(series, store)
    vi.advanceTimersByTime(14 * 60_000)
    expect(pendingPage('a', store)).toBe(series)
    vi.advanceTimersByTime(2 * 60_000)
    expect(pendingPage('a', store)).toBeUndefined()
  })

  it('is not opened for another student than the one whose session ended', () => {
    signedInAs('a', store)
    rememberPage(at('/apps/private'), store)
    expect(pendingPage('b', store)).toBeUndefined()
    rememberPage(at('/apps/private'), store)
    expect(pendingPage('a', store)).toBe('/apps/private')
  })

  it('is dropped by signing out', () => {
    const replace = vi.fn()
    vi.stubGlobal('location', { replace })
    signedInAs('a', store)
    returnTo('/apps/private', store)
    leaveSignedOut(store)
    expect(replace).toHaveBeenCalledWith('/signin')
    expect(pendingPage('b', store)).toBeUndefined()
  })

  it('keeps the fragment of a QR approval', () => {
    rememberPage(at('/scan#code'), store)
    expect(pendingPage('a', store)).toBe('/scan#code')
  })

  it.each(['//evil.test/x', '/\\evil.test', 'https://evil.test/', '/signin?challenge=c', '/api/signin/callback?code=1', '/auth/login?login_challenge=c', '/'])('never goes to %s', page => {
    returnTo(page, store)
    expect(pendingPage('a', store)).toBeUndefined()
  })
})
