import { RequestError } from '../api'
import { consentScopes } from '../mini/api'
import type { MiniScope } from '../mini/api'

export interface Answer { data: unknown; at: string; next_at: string | null }
export interface FeedState {
  loading: boolean
  /** When the shown data was made. */
  at?: string
  problem?: 'failed' | 'timeout' | 'offline' | 'gone'
  consent?: MiniScope[]
  /** A refresh was asked for too early and happens then. */
  wait?: number
}
type Slots = (work: () => Promise<void>) => Promise<void>

const minute = 60_000

/** Lets `count` pieces of work run at once; the others wait their turn. */
export function limiter(count: number): Slots {
  const queue: (() => void)[] = []
  let running = 0
  return async work => {
    if (running >= count) await new Promise<void>(resolve => queue.push(resolve))
    else running += 1
    try {
      await work()
    } finally {
      const next = queue.shift()
      if (next) next()
      else running -= 1
    }
  }
}

/** All apps share a few server slots, so the whole portal asks for two widgets at a time. */
const portalSlots = limiter(2)

/** Decides when one widget's data is asked for: only while it is on screen, and not before it is due. */
export function createFeed({ ask, refreshSeconds, show, fail, change, slots = portalSlots }: {
  ask: (refresh: boolean) => Promise<Answer>; refreshSeconds: number; slots?: Slots
  show: (answer: Answer) => void; fail: (code: string) => void; change: (state: FeedState) => void
}) {
  let state: FeedState = { loading: false }
  let active = false
  let stopped = false
  let running = false
  let forced = false
  let asked = -Infinity
  let due = 0
  let timer: ReturnType<typeof setTimeout> | undefined

  const set = (next: Partial<FeedState>) => {
    state = { ...state, ...next }
    if (!stopped) change(state)
  }

  function schedule() {
    clearTimeout(timer)
    if (active && !stopped && !running && due !== Infinity) timer = setTimeout(() => { void load() }, Math.max(0, due - Date.now()))
  }

  async function load() {
    running = true
    await slots(async () => {
      // Hidden while it waited for its turn: it stays due.
      if (!active || stopped) return
      const refresh = forced
      forced = false
      asked = Date.now()
      set({ loading: true })
      try {
        const answer = await ask(refresh)
        if (stopped) return
        const now = Date.now()
        const next = answer.next_at === null ? Infinity : Date.parse(answer.next_at)
        // An old answer can be due already, and clocks differ: never sooner than a minute then.
        due = next === Infinity ? Infinity : next > now ? Math.min(next, now + Math.max(refreshSeconds * 1000, minute)) : now + minute
        set({ at: answer.at, problem: undefined, consent: undefined, wait: undefined })
        show(answer)
      } catch (error) {
        if (!stopped) refused(error, refresh)
      } finally {
        set({ loading: false })
      }
    })
    running = false
    schedule()
  }

  function refused(error: unknown, refresh: boolean) {
    const now = Date.now()
    const known = error instanceof RequestError ? error : undefined
    const scopes = consentScopes(error)
    if (scopes) {
      due = Infinity
      set({ consent: scopes, problem: undefined, wait: undefined })
    } else if (known?.status === 429) {
      const seconds = Number(known.body?.retry_after)
      due = now + (seconds > 0 ? seconds * 1000 : minute)
      forced = refresh
      set({ wait: due, problem: undefined })
    } else if (known?.code === 'widget_not_found' || known?.status === 401) {
      due = Infinity
      set({ problem: known.status === 401 ? 'failed' : 'gone', consent: undefined, wait: undefined })
    } else {
      due = now + minute
      set({ problem: known?.code === 'widget_backend_timeout' ? 'timeout' : navigator.onLine === false ? 'offline' : 'failed', wait: undefined })
      fail(known?.code ?? 'widget_backend_failed')
    }
  }

  return {
    activate(on: boolean) {
      active = on
      schedule()
    },
    /** `byWidget`: the widget's own code asked, so it waits out the minute the server would refuse anyway. */
    refresh(byWidget = false) {
      const now = Date.now()
      if (stopped || state.consent || state.problem === 'gone' || (state.wait ?? 0) > now) return
      forced = true
      due = byWidget ? Math.max(now, asked + minute) : now
      schedule()
    },
    retry() {
      due = 0
      set({ consent: undefined, problem: undefined, wait: undefined })
      schedule()
    },
    stop() {
      stopped = true
      clearTimeout(timer)
    },
  }
}
export type Feed = ReturnType<typeof createFeed>
