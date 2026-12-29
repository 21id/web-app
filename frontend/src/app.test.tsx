// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Student } from './api'

/** Boots the real entry point on an address, against a small in-memory API. */
const student: Student = {
  id: 'student-1', nickname: 'sample', name: 'Sam', surname: 'Ple', phone_number: '', isic: '', photo_url: '', campus: 'Tashkent', wave: 'W1',
  tribe_logo: '', communities: [], card: { student_id: '01 001 001', document: 'DTAS 000001', spic: '1' }, language: 'en', telegram_linked: true, public_profile: { enabled: false, url: null },
  accounts: [{ id: 'student-1', nickname: 'sample', main: true }],
  devices: [
    { id: 'phone', label: 'Mozilla/5.0 (iPhone) Safari/604.1', current: false, last_seen: '2026-01-01T10:00:00Z' },
    { id: 'this', label: 'Mozilla/5.0 (Macintosh; Intel Mac OS X) Chrome/140.0', current: true, last_seen: '2026-01-02T10:00:00Z' },
  ],
  grants_available: true, grants: [], apps: [],
}
const contacts = { telegram: 'sample', phone: '', other: [], sharing: { telegram: 'students', phone: 'nobody', other: 'nobody' } }

// Every boot loads a fresh copy of the app, and React with it.
let act: typeof import('react').act
vi.setConfig({ testTimeout: 20_000 })
let me: Student
let signedIn: boolean
let calls: string[]
let bodies: Record<string, unknown>
const leaveSignedOut = vi.fn()
let answers: Record<string, () => Response>
const json = (body: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(body), { status })
const settle = (ms = 0) => act(() => new Promise(resolve => setTimeout(resolve, ms)))
/** Waits for a condition, not for a time: a busy machine is slower than any fixed pause. */
const until = async (ready: () => unknown) => {
  for (let turn = 0; turn < 300 && !ready(); turn += 1) await settle(10)
  expect(ready()).toBeTruthy()
}
const shows = (text: string) => until(() => page().includes(text))
const page = () => document.body.textContent ?? ''
const button = (text: string, scope: ParentNode = document) => [...scope.querySelectorAll<HTMLElement>('button, a')].find(node => node.textContent === text)
const click = async (node: HTMLElement | undefined) => {
  expect(node).toBeTruthy()
  await act(async () => { node!.click() })
  await settle()
}

async function open(path: string) {
  history.replaceState(null, '', path)
  document.body.innerHTML = '<div id="root"></div>'
  vi.resetModules()
  vi.doMock('./signin-return', async original => ({ ...await original<typeof import('./signin-return')>(), leaveSignedOut }))
  act = (await import('react')).act
  await act(async () => { await import('./main') })
  await until(() => document.querySelector('h1'))
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
  vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  me = { ...student }
  signedIn = true
  calls = []
  bodies = {}
  leaveSignedOut.mockReset()
  answers = {}
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace('/api', '').split('?')[0]
    const key = `${init.method} ${path}`
    calls.push(key)
    if (typeof init.body === 'string') bodies[key] = JSON.parse(init.body)
    if (path === '/config') return json({ bot_username: 'demo' })
    if (!signedIn) return json({ detail: 'Sign in to continue' }, 401)
    if (answers[key]) return answers[key]()
    if (path === '/me') return json(me)
    if (path === '/me/contacts') return json(contacts)
    if (path === '/school/tribes') return json({ membership: null })
    if (path === '/public-profile') return json({ settings: { enabled: false, show_name: false, show_photo: false, modules: [] }, stats: { campus: '', wave: '', projects: 0 } })
    if (path === '/me/security-events') return json({ items: [], next: null })
    return json({ items: [] })
  }))
})
afterEach(() => { vi.unstubAllGlobals(); sessionStorage.clear() })

describe('unknown addresses', () => {
  it('says the page does not exist instead of opening the profile', async () => {
    await open('/no-such-page')
    expect(document.querySelector('h1')?.textContent).toBe('Page not found')
    expect(button('Go to Home')?.getAttribute('href')).toBe('/')
    expect(document.title).toBe('Page not found · 21ID')
  })
})

describe('settings', () => {
  it('rewrites an old address and marks the section', async () => {
    await open('/devices')
    expect(location.pathname).toBe('/settings/security')
    expect(document.querySelector('h1')?.textContent).toBe('Settings')
    expect(document.querySelector('.section-nav [aria-current=page]')?.textContent).toBe('Security')
    expect(document.title).toBe('Security · Settings · 21ID')
  })

  it('keeps every way to sign in and every session on one page', async () => {
    await open('/settings/security')
    for (const text of ['School email', 'Telegram', '21ID Face ID', 'Devices', 'Security history', 'End all sessions']) await shows(text)
  })

  it('signs this device out from the sidebar', async () => {
    await open('/profile')
    await click(button('Sign out', document.querySelector('.sidebar')!))
    expect(calls).toContain('POST /logout')
    expect(calls.filter(call => call.startsWith('DELETE'))).toEqual([])
    expect(leaveSignedOut).toHaveBeenCalledOnce()
  })

  it('leaves for sign-in after ending every session, without loading a linked account', async () => {
    answers['POST /me/sessions/end'] = () => json({ ok: true, signed_out: true })
    await open('/settings/security')
    await click(button('End all sessions'))
    calls = []
    await click(button('End all sessions', document.querySelector('dialog')!))
    expect(leaveSignedOut).toHaveBeenCalledOnce()
    expect(calls).toEqual(['POST /me/sessions/end'])
  })

  it('stays when only another device was signed out', async () => {
    answers['DELETE /devices/phone'] = () => json({ signed_out: false })
    await open('/settings/security')
    await click(button('Sign out', document.querySelector('.settings-sections')!))
    await click(button('Sign out device'))
    await until(() => !document.querySelector('dialog'))
    expect(leaveSignedOut).not.toHaveBeenCalled()
  })

  it('offers every way to sign in when an account is added', async () => {
    await open('/settings/accounts')
    expect(button('Add account')?.getAttribute('href')).toBe('/api/signin/start')
  })

  it('saves the messages switch and shows what the server stored', async () => {
    answers['GET /app-notifications/preference'] = () => json({ app_messages: true })
    answers['PATCH /app-notifications/preference'] = () => json({ app_messages: false })
    vi.stubGlobal('fetch', (original => (url: string, init: RequestInit) => url === '/auth/scopes' ? json([]) : original(url, init))(fetch as unknown as (url: string, init: RequestInit) => Promise<Response>))
    await open('/settings/apps')
    const toggle = () => document.querySelector<HTMLElement>('[role=switch][aria-label="Let apps message me"]')
    await until(() => toggle()?.getAttribute('aria-checked') === 'true')
    await click(toggle()!)
    expect(bodies['PATCH /app-notifications/preference']).toEqual({ app_messages: false })
    expect(toggle()!.getAttribute('aria-checked')).toBe('false')
  })

  it('offers to sign out in the More menu', async () => {
    await open('/')
    await click(document.querySelector<HTMLElement>('.mobile-nav button')!)
    expect(button('Sign out', document.querySelector('dialog')!)).toBeTruthy()
  })
})

describe('signing in to an app', () => {
  const linked = [{ id: 'student-1', nickname: 'sample', main: true }, { id: 'student-2', nickname: 'peer', main: false }]
  let submit: ReturnType<typeof vi.spyOn>
  beforeEach(() => {
    submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => undefined)
    answers['GET /login-info'] = () => json({ name: 'Atlas', first_party: false })
    answers['POST /handoff'] = () => json({ token: 'one-use' })
  })
  afterEach(() => submit.mockRestore())

  it('goes straight on with the only account', async () => {
    await open('/signin?challenge=abc')
    await until(() => submit.mock.calls.length)
    expect(bodies['POST /handoff']).toEqual({ challenge: 'abc' })
    expect(document.querySelector<HTMLInputElement>('input[name=token]')!.value).toBe('one-use')
    expect(button('Continue')).toBeUndefined()
  })

  it('asks which of several accounts to use', async () => {
    me = { ...student, accounts: linked }
    answers['POST /accounts/student-2/main'] = () => json(null)
    await open('/signin?challenge=abc')
    await shows('Choose a 21ID account')
    expect(calls).not.toContain('POST /handoff')
    await click(document.querySelector<HTMLElement>('input[value=student-2]')!)
    await click(button('Continue'))
    expect(calls.filter(call => call.startsWith('POST'))).toEqual(['POST /accounts/student-2/main', 'POST /handoff'])
    expect(submit).toHaveBeenCalledOnce()
  })

  it('keeps a way on when the app cannot be opened', async () => {
    answers['POST /handoff'] = () => json({ detail: 'Login request expired' }, 410)
    await open('/signin?challenge=abc')
    await shows('Login request expired')
    expect(button('Continue')).toBeTruthy()
    expect(button('Use another account')).toBeTruthy()
  })
})

describe('Face ID setup', () => {
  const setup = async (choice: string | null) => {
    answers['GET /config'] = () => json({})
    answers['GET /face/room'] = () => json({ enabled: false, enrolled: false, choice })
    vi.stubGlobal('fetch', (original => (url: string, init: RequestInit) => url === '/api/config' ? json({ bot_username: 'demo', face_available: true }) : original(url, init))(fetch as unknown as (url: string, init: RequestInit) => Promise<Response>))
    await open('/settings/security')
    await shows('Not set up')
    expect(document.querySelector('dialog')).toBeNull()
    await click(button('Set up'))
    await until(() => document.querySelector('dialog [role=switch]'))
    return document.querySelector('dialog [role=switch]')!.getAttribute('aria-checked')
  }
  it('starts with recognition at terminals on and says so', async () => {
    expect(await setup(null)).toBe('true')
    expect(document.querySelector('dialog')!.textContent).toContain('Terminals and door cameras can recognise you. On by default. You can turn it off here or later in Security.')
  })
  it('starts with it off for a student who turned it off before', async () => {
    expect(await setup('off')).toBe('false')
  })
  it.each([[null, true, false], ['off', false, false], [null, false, true], ['off', true, true]])('sends the choice every time (stored %s, sent %s)', async (stored, sent, toggled) => {
    const stream = { getTracks: () => [] }
    vi.stubGlobal('MediaStream', class { static [Symbol.hasInstance](value: unknown) { return value === stream } })
    Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia: async () => stream } })
    answers['POST /face/start'] = () => json({ code: 'face_busy', message: 'x' }, 503)
    await setup(stored)
    if (toggled) await click(document.querySelector<HTMLElement>('dialog [role=switch]')!)
    await click(document.querySelector<HTMLElement>('.face-slide-knob')!)
    await act(async () => { document.querySelector('video')!.dispatchEvent(new Event('canplay')) })
    await until(() => bodies['POST /face/start'])
    expect(bodies['POST /face/start']).toEqual({ nickname: 'sample', enroll: true, consent: true, room: sent })
  })
})

describe('expired session', () => {
  async function expireWhileTyping() {
    await open('/profile#contacts')
    await until(() => document.querySelector('input[type=tel]'))
    const phone = document.querySelector<HTMLInputElement>('input[type=tel]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(phone, '+998901234567')
      phone.dispatchEvent(new Event('input', { bubbles: true }))
    })
    signedIn = false
    await click(button('Save contacts'))
    await shows('Your session has ended')
    return phone
  }

  it('offers to sign in on another tab and keeps what was typed', async () => {
    const phone = await expireWhileTyping()
    const dialog = [...document.querySelectorAll('dialog')].find(node => node.textContent?.includes('Your session has ended'))!
    const link = button('Sign in again', dialog)!
    expect(link.getAttribute('href')).toBe('/api/signin/start')
    expect(link.getAttribute('target')).toBe('_blank')

    signedIn = true
    await act(async () => { window.dispatchEvent(new Event('focus')) })
    await until(() => !page().includes('Your session has ended'))
    expect(phone.isConnected).toBe(true)
    expect(phone.value).toBe('+998901234567')
  })

  it('stays open while nobody has signed in', async () => {
    await expireWhileTyping()
    await act(async () => { window.dispatchEvent(new Event('focus')) })
    await settle()
    expect(page()).toContain('Your session has ended')
  })
})

describe('first sign-in', () => {
  beforeEach(() => {
    me = { ...student, card: null, onboarding: true }
    answers['POST /onboarding/complete'] = () => { me = { ...me, card: student.card }; return json({ steps: [], card_error: null }) }
    answers['POST /onboarding/finish'] = () => { me = { ...me, onboarding: false }; return json(null, 204) }
    localStorage.clear()
  })
  const step = () => document.querySelector('[role=progressbar]')?.getAttribute('aria-valuenow')

  it('takes the whole screen, then shows the page that was opened', async () => {
    await open('/settings/accounts')
    await shows('Add your photo')
    expect(document.querySelector('.sidebar, .mobile-nav')).toBeNull()
    await click(button('Skip'))
    await click(button('Skip'))
    await click(button('Skip'))
    await shows('Your digital card is ready')
    expect(calls).not.toContain('POST /onboarding/finish')
    await click(button('Start using 21ID'))
    await shows('Linked accounts')
    expect(location.pathname).toBe('/settings/accounts')
    expect(calls).toContain('POST /onboarding/finish')
    expect(document.querySelector('.sidebar')).toBeTruthy()
  })

  it('resumes at the same step after a reload', async () => {
    await open('/')
    await click(button('Skip'))
    await open('/')
    await shows('Check your name')
    expect(step()).toBe('2')
    await click(button('Back'))
    expect(step()).toBe('1')
  })

  it('can be skipped as a whole and still issues the card', async () => {
    await open('/')
    await click(button('Skip setup'))
    await until(() => document.querySelector('.sidebar'))
    expect(calls).toContain('POST /onboarding/finish')
    expect(calls).toContain('POST /onboarding/complete')
  })

  it('does not hold up a QR sign-in', async () => {
    await open('/scan')
    expect(document.querySelector('.welcome')).toBeNull()
  })

  it('never shows to a student who is past it', async () => {
    me = { ...student, card: null }
    await open('/')
    expect(document.querySelector('.welcome')).toBeNull()
    expect(calls).not.toContain('POST /onboarding/finish')
  })
})

describe('card QR', () => {
  it('warns that the public page is closed and offers to publish it instead of a QR', async () => {
    await open('/card')
    await shows('Your public profile is off')
    expect(document.querySelector('.id-card-back svg[role=img] svg title')).toBeNull()
    expect([...document.querySelectorAll('a')].find(node => node.textContent === 'Publish profile')?.getAttribute('href')).toBe('/profile/public')
    await click(button('Public profile', document.querySelector('.id-card-actions')!))
    expect(document.querySelector('dialog')?.querySelector('svg[role=img], .public-share-qr')).toBeNull()
  })

  it('shows the QR without a warning once the page is published', async () => {
    me = { ...student, public_profile: { enabled: true, url: 'https://21id.example/sample' } }
    await open('/card')
    await until(() => document.querySelector('.id-card-back'))
    expect(page()).not.toContain('Your public profile is off')
    await click(button('Public profile', document.querySelector('.id-card-actions')!))
    expect(document.querySelector('dialog .public-share-qr')).toBeTruthy()
    expect(button('Open in a new tab')?.getAttribute('href')).toBe('https://21id.example/sample')
  })
})

describe('physical card page', () => {
  const order = {
    id: 'o1', application_id: 'a1', series_id: 's1', status: 'reserved', payment_status: 'pending', price_tiyin: 5000000, pickup_campus: 'Tashkent', offer_version: '1',
    checkout_url: 'https://pay.example/o1', payment_view_url: null, can_cancel: true, expires_at: '2030-01-02T10:00:00Z', needs_refund: false,
    series_name: 'Spring', offer_url: 'https://x.example/1/offer.pdf', details_deadline: '2030-01-03T10:00:00Z', photo_status: 'pending', photo_reason: null, can_change_details: false, card: null,
    timeline: [{ step: 'ordered', state: 'done', at: '2026-01-01T10:00:00Z' }, { step: 'paid', state: 'current', at: null }],
  }
  const cancelled = { status: 'cancelled', can_cancel: false, timeline: [order.timeline[0], { step: 'cancelled', state: 'done', at: '2026-01-01T11:00:00Z' }] as never }
  let orders: (typeof order)[]
  beforeEach(() => {
    orders = [order]
    answers['GET /physical'] = () => json({ rows: [], preview: { name: 'Sam', surname: 'Ple', nickname: 'sample', campus: 'Tashkent', photo_url: '' }, version: 'v1' })
    answers['GET /issuance/series'] = () => json([])
    answers['GET /issuance/orders'] = () => json(orders)
    answers['POST /issuance/orders/o1/refresh'] = () => json(orders[0])
  })

  it('cancels an unpaid order after a confirmation', async () => {
    answers['POST /issuance/orders/o1/cancel'] = () => { orders = [{ ...order, ...cancelled, checkout_url: null as never, expires_at: null as never }]; return json(orders[0]) }
    await open('/card?tab=physical')
    await shows('Pay before')
    await click(button('Cancel order'))
    expect(calls).not.toContain('POST /issuance/orders/o1/cancel')
    await click(button('Cancel order', document.querySelector('dialog')!))
    await until(() => document.querySelector('.timeline')?.textContent?.includes('Cancelled'))
    expect(page()).toContain('Payment: Unpaid')
    expect(button('Cancel order')).toBeUndefined()
    expect(button('Continue to payment')).toBeUndefined()
  })

  it('keeps the order when the payment cannot be checked', async () => {
    answers['POST /issuance/orders/o1/cancel'] = () => json({ code: 'payment_status_unknown', message: 'x' }, 503)
    await open('/card?tab=physical')
    await shows('Pay before')
    await click(button('Cancel order'))
    await click(button('Cancel order', document.querySelector('dialog')!))
    await shows('The payment could not be checked, so nothing was changed.')
    expect(button('Cancel order')).toBeTruthy()
  })

  it('shows a payment that arrived after the cancellation', async () => {
    orders = [{ ...order, ...cancelled, needs_refund: true }]
    await open('/card?tab=physical')
    await shows('Paid after cancellation, refund needed')
    expect(page()).toContain('an administrator has to return the money')
  })

  it('offers no cancellation for an order whose payment was never confirmed', async () => {
    orders = [{ ...order, payment_status: 'unknown', can_cancel: false, expires_at: null as never }]
    await open('/card?tab=physical')
    await shows('Do not pay again')
    expect(button('Cancel order')).toBeUndefined()
    expect(calls).not.toContain('POST /issuance/orders/o1/refresh')
  })

  it('keeps the page when the payment status of one order cannot be refreshed', async () => {
    answers['POST /issuance/orders/o1/refresh'] = () => json({ detail: 'Payment verification unavailable' }, 502)
    await open('/card?tab=physical')
    await shows('Payment verification unavailable')
    expect(page()).toContain('Payment: Awaiting payment')
    expect(button('Cancel order')).toBeTruthy()
  })
})
