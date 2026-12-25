import { afterEach, describe, expect, it, vi } from 'vitest'
import { secondFactorChallenge, submitFaceCode } from './face'

afterEach(() => vi.unstubAllGlobals())

describe('face second factor', () => {
  it('does not treat a matching face as a completed sign-in', () => {
    expect(secondFactorChallenge({ status: 'second_factor', id: 'challenge-1', demo_code: '123456' }, false)).toEqual({ id: 'challenge-1', demo_code: '123456' })
    expect(secondFactorChallenge({ status: 'ready' }, false)).toBeUndefined()
  })

  it('rejects a second-factor result for enrollment or without a challenge id', () => {
    expect(() => secondFactorChallenge({ status: 'second_factor', id: 'challenge-1' }, true)).toThrow()
    expect(() => secondFactorChallenge({ status: 'second_factor' }, false)).toThrow()
  })

  it('verifies the trimmed code against the challenge and resolves once ready', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ status: 'ready' }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await submitFaceCode({ id: 'challenge-1' }, ' 123456 ', new AbortController().signal, 'acct')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/face/verify')
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body as string)).toEqual({ id: 'challenge-1', code: '123456' })
    expect((init.headers as Headers).get('X-21ID-Account')).toBe('acct')
  })

  it('surfaces a wrong code without completing', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ detail: 'Invalid code' }), { status: 400 })))
    await expect(submitFaceCode({ id: 'challenge-1' }, '000000', new AbortController().signal)).rejects.toThrow('Invalid code')
  })
})
