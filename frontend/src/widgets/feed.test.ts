import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RequestError } from '../api'
import { createFeed, limiter } from './feed'
import type { Answer, FeedState } from './feed'

const T0 = Date.parse('2026-01-01T00:00:00Z')
const answer = (seconds: number | null, data: unknown = 1): Answer =>
  ({ data, at: new Date(Date.now()).toISOString(), next_at: seconds === null ? null : new Date(Date.now() + seconds * 1000).toISOString() })
let asks: boolean[]
let reply: () => Promise<Answer>
let state: FeedState
const show = vi.fn()
const fail = vi.fn()
const run = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const feed = (refreshSeconds = 120, slots = limiter(2)) => createFeed({
  ask: refresh => { asks.push(refresh); return reply() }, refreshSeconds, show, fail, change: next => { state = next }, slots,
})

beforeEach(() => {
  vi.useFakeTimers({ now: T0 })
  vi.clearAllMocks()
  asks = []
  reply = async () => answer(120)
})
afterEach(() => { vi.useRealTimers() })

describe('widget data', () => {
  it('asks when shown, again when due, and never while hidden', async () => {
    const one = feed()
    await run(1000)
    expect(asks).toEqual([])
    one.activate(true)
    await run(0)
    expect(asks).toEqual([false])
    one.activate(false)
    await run(600_000)
    expect(asks).toHaveLength(1)
    one.activate(true)
    await run(0)
    expect(asks).toHaveLength(2)
    one.activate(false)
    one.activate(true)
    await run(60_000)
    expect(asks, 'not due yet').toHaveLength(2)
    await run(60_000)
    expect(asks).toHaveLength(3)
    one.stop()
    await run(600_000)
    expect(asks).toHaveLength(3)
  })

  it('makes at most two calls at a time and skips a widget hidden while it waited', async () => {
    const done: (() => void)[] = []
    reply = () => new Promise(resolve => done.push(() => resolve(answer(120))))
    const slots = limiter(2)
    const feeds = [feed(120, slots), feed(120, slots), feed(120, slots), feed(120, slots)]
    for (const one of feeds) one.activate(true)
    await run(0)
    expect(asks).toHaveLength(2)
    feeds[2].activate(false)
    done[0]()
    await run(0)
    expect(asks).toHaveLength(3)
    done[1]()
    done[2]()
    await run(0)
    expect(asks, 'the hidden one was not asked').toHaveLength(3)
    feeds[2].activate(true)
    await run(0)
    expect(asks).toHaveLength(4)
  })

  it('does not hammer the server when an old answer is already due', async () => {
    reply = async () => ({ data: 1, at: '2025-12-31T20:00:00Z', next_at: '2025-12-31T20:02:00Z' })
    feed().activate(true)
    await run(59_000)
    expect(asks).toHaveLength(1)
    await run(2000)
    expect(asks).toHaveLength(2)
  })

  it('a widget without a schedule waits for a refresh', async () => {
    reply = async () => answer(null)
    const one = feed(0)
    one.activate(true)
    await run(86_400_000)
    expect(asks).toEqual([false])
    one.refresh()
    await run(0)
    expect(asks).toEqual([false, true])
  })

  it('waits as long as the server says after "too soon", without an error', async () => {
    const one = feed()
    one.activate(true)
    await run(0)
    reply = async () => { throw new RequestError(429, 'x', 'widget_refresh_too_soon', { retry_after: 40 }) }
    one.refresh()
    await run(0)
    expect(state).toMatchObject({ problem: undefined, wait: Date.now() + 40_000 })
    expect(fail).not.toHaveBeenCalled()
    one.refresh()
    await run(39_000)
    expect(asks).toHaveLength(2)
    reply = async () => answer(120)
    await run(1000)
    expect(asks).toEqual([false, true, true])
    expect(state.wait).toBeUndefined()
  })

  it('a widget cannot ask more than once a minute, the student can', async () => {
    const one = feed()
    one.activate(true)
    await run(0)
    for (let i = 0; i < 50; i++) one.refresh(true)
    await run(30_000)
    expect(asks).toHaveLength(1)
    await run(31_000)
    expect(asks).toEqual([false, true])
    one.refresh()
    await run(0)
    expect(asks).toHaveLength(3)
  })

  it('keeps the last data on a failure, names a timeout, and tries again later', async () => {
    const one = feed()
    one.activate(true)
    await run(0)
    const { at } = state
    reply = async () => { throw new RequestError(504, 'x', 'widget_backend_timeout') }
    await run(120_000)
    expect(state).toMatchObject({ at, problem: 'timeout' })
    expect(fail).toHaveBeenCalledWith('widget_backend_timeout')
    reply = async () => answer(120)
    await run(60_000)
    expect(state.problem).toBeUndefined()
    expect(show).toHaveBeenCalledTimes(2)
  })

  it('stops at missing consent and at a removed widget', async () => {
    const scopes = [{ id: 'email' }]
    reply = async () => { throw new RequestError(409, 'x', 'consent_required', { scopes }) }
    const one = feed()
    one.activate(true)
    await run(600_000)
    expect(asks).toHaveLength(1)
    expect(state.consent).toEqual(scopes)
    reply = async () => { throw new RequestError(404, 'x', 'widget_not_found') }
    one.retry()
    await run(600_000)
    expect(asks).toHaveLength(2)
    expect(state).toMatchObject({ consent: undefined, problem: 'gone' })
  })
})
