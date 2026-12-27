import { afterEach, describe, expect, it, vi } from 'vitest'
import { RequestError } from '../api'
import { cameraProblem, faceProblem, secondFactorChallenge, segmentFill, submitFaceCode } from './face'

afterEach(() => vi.unstubAllGlobals())

describe('face second factor', () => {
  it('signs in directly on a ready match, with no email code', () => {
    expect(secondFactorChallenge({ status: 'ready' }, false)).toBeUndefined()
  })

  it('asks for the email code only when the server answers second_factor', () => {
    expect(secondFactorChallenge({ status: 'second_factor', id: 'challenge-1', demo_code: '123456' }, false)).toEqual({ id: 'challenge-1', demo_code: '123456' })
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

describe('face camera permission', () => {
  it('tells a denied permission apart from a missing or busy camera', () => {
    const failure = (name: string) => Object.assign(new Error(name), { name })
    expect(cameraProblem(failure('NotAllowedError'))).toBe('denied')
    expect(cameraProblem(failure('NotFoundError'))).toBe('missing')
    expect(cameraProblem(failure('NotReadableError'))).toBe('busy')
  })
})

describe('face retry', () => {
  const retry = { id: 'challenge-1', directions: ['left', 'up'], expires_at: '2030-01-01T00:00:00Z' }

  it('keeps the new directions so the student records again without starting over', () => {
    const problem = faceProblem(new RequestError(403, 'no', 'movement_not_matched', { retry }))
    expect(problem.retry).toEqual(retry)
    expect(problem.tips.length).toBeGreaterThan(0)
    expect(problem.blocked).toBe(false)
    expect(problem.reauth).toBe(false)
  })

  it('honours the server wait, asks to sign in again and stops after too many failures', () => {
    expect(faceProblem(new RequestError(429, 'slow', 'rate_limited', { retry_after: 12 })).waitSeconds).toBe(12)
    expect(faceProblem(new RequestError(428, 'again', 'reauth_required')).reauth).toBe(true)
    expect(faceProblem(new RequestError(429, 'no', 'too_many_failures')).blocked).toBe(true)
  })
})

describe('face ring', () => {
  it('fills finished turns, follows the head on the asked one and leaves later ones empty', () => {
    expect(segmentFill(['up', 'left', 'down', 'right'], 2, 0.4)).toEqual({ up: 1, left: 1, down: 0.4 })
  })

  it('says which step a head turn stopped at', () => {
    const note = (body: Record<string, unknown>) => faceProblem(new RequestError(422, 'no', 'movement_not_matched', body)).note
    expect(note({ step: 3, reached: 60, wrong: 0 })?.values).toEqual({ step: 3, percent: 60 })
    expect(note({ step: 0, reached: 0, wrong: 0 })?.values).toBeUndefined()
  })
})
