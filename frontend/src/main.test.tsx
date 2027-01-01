// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { button, click, dialog, find, offline, page, refusal, reply, routes, sent, settle, setup, show, shows, until } from '../test/harness'
import type { Student } from './api'
// The entry point runs on import, so each boot below imports it again.
import type * as SigninReturn from './signin-return'

/** Boots the real entry point on an address; location.replace is recorded instead of leaving the page. */
setup()
vi.setConfig({ testTimeout: 20_000 })

const student: Student = {
  id: 'student-1', nickname: 'sample', name: 'Sam', surname: 'Ple', phone_number: '', isic: '', photo_url: '', campus: 'Tashkent', wave: 'W1',
  tribe_logo: '', communities: [], card: { student_id: '01 001 001', document: 'DTAS 000001', spic: '1' }, language: 'en', telegram_linked: true, public_profile: { enabled: false, url: null },
  accounts: [{ id: 'student-1', nickname: 'sample', main: true }],
  devices: [{ id: 'phone', label: 'Mozilla/5.0 (iPhone) Safari/604.1', current: false, last_seen: '2026-01-01T10:00:00Z' }],
  grants_available: true, grants: [], apps: [],
}
const replace = vi.fn()
const leaveSignedOut = vi.fn()
const realLocation = window.location

async function boot(address: string, me: Partial<Student> | null = {}) {
  replace.mockReset()
  leaveSignedOut.mockReset()
  history.replaceState(null, '', address)
  vi.stubGlobal('location', {
    get pathname() { return realLocation.pathname }, get search() { return realLocation.search }, get hash() { return realLocation.hash },
    get href() { return realLocation.href }, get origin() { return realLocation.origin }, replace, assign: replace, reload: replace,
  })
  routes['GET /config'] ??= { bot_username: 'demo' }
  routes['GET /me'] ??= me ? { ...student, ...me } : refusal(401, 'Sign in to continue')
  const mount = document.body.appendChild(document.createElement('div'))
  mount.id = 'root'
  vi.resetModules()
  vi.doMock('./signin-return', async original => ({ ...await original<typeof SigninReturn>(), leaveSignedOut }))
  await import('./main')
  await settle()
}
const telegram = (extra: object = {}) => {
  const app = { initData: 'signed', ready: vi.fn(), expand: vi.fn(), setHeaderColor: vi.fn(), setBackgroundColor: vi.fn(), ...extra }
  window.Telegram = { WebApp: app }
  return app
}
const heading = () => document.querySelector('h1')?.textContent

describe('a visitor without a session', () => {
  it('leaves for sign-in and remembers the page that was asked for', async () => {
    await boot('/card?tab=physical', null)
    await until(() => replace.mock.calls.length, 'leaves')
    expect(replace).toHaveBeenCalledWith('/api/signin/start')
    expect(sessionStorage.getItem('21id:return')).toBe('/card?tab=physical')
  })

  it('opens an app that needs no sign-in, and signs in from there', async () => {
    routes['GET /public/mini-apps/demo'] = { id: 'a1', slug: 'demo', name: 'Demo app', icon_url: '', description: 'x', url: 'https://demo.21app.uz/' }
    await boot('/mini/demo', null)
    await until(() => document.querySelector('iframe'), 'frame')
    expect(document.querySelector('iframe')?.getAttribute('src')).toBe('https://demo.21app.uz/')
    expect(find('Report app')).toBeFalsy()
    expect(replace).not.toHaveBeenCalled()
  })

  it('leaves for sign-in when the app is not open to visitors', async () => {
    routes['GET /public/mini-apps/demo'] = refusal(404, 'Application not found')
    await boot('/mini/demo', null)
    await until(() => replace.mock.calls.length, 'leaves')
    expect(replace).toHaveBeenCalledWith('/api/signin/start')
    expect(sessionStorage.getItem('21id:return')).toBe('/mini/demo')
  })

  it('scans the QR of a screen as a guest or signs in and comes back to it', async () => {
    const address = `/terminal-login#${'a'.repeat(43)}.K7QM3XRA`
    await boot(address, null)
    await shows('Open the link from your invitation and scan there.')
    expect(replace).not.toHaveBeenCalled()
    expect(sent('POST')).toHaveLength(0)
    const link = find('Sign in with 21ID')!
    expect(link.getAttribute('href')).toBe('/api/signin/start')
    link.addEventListener('click', event => event.preventDefault())
    await click(link)
    expect(sessionStorage.getItem('21id:return')).toBe(address)
  })

  it('is told when hosted sign-in failed, without looping back to it', async () => {
    await boot('/?signin=failed', null)
    await shows('Sign-in failed. Try again.')
    expect(find('Sign in with 21ID')?.getAttribute('href')).toBe('/api/signin/start')
    expect(replace).not.toHaveBeenCalled()
  })

  it('stays with the reason when the account cannot be loaded at all', async () => {
    routes['GET /me'] = offline()
    routes['GET /config'] = offline()
    await boot('/')
    await shows('Failed to fetch')
    expect(replace).not.toHaveBeenCalled()
  })

  it('reads the shared page of a card series', async () => {
    await boot('/physical?series=spring', null)
    await shows('This link does not work')
    expect(replace).not.toHaveBeenCalled()
  })

  it('is signed in by the Telegram Mini App and follows the theme there', async () => {
    const app = telegram()
    let signedIn = false
    routes['GET /me'] = () => signedIn ? reply(200, student) : reply(401, { message: 'Sign in to continue' })
    routes['POST /login'] = () => { signedIn = true; return {} }
    await boot('/')
    await until(() => document.querySelector('.sidebar, .mobile-nav'), 'signed in')
    expect(sent('POST', '/login')[0].body).toEqual({ init_data: 'signed' })
    expect(app.ready).toHaveBeenCalled()
    document.documentElement.dataset.theme = 'light'
    window.dispatchEvent(new Event('21id:themechange'))
    expect(app.setHeaderColor).toHaveBeenLastCalledWith('#f5f6f5')
    delete document.documentElement.dataset.theme
    window.dispatchEvent(new Event('21id:themechange'))
    expect(app.setBackgroundColor).toHaveBeenLastCalledWith('#161616')
    expect(find('Sign out')).toBeUndefined()
  })

  it('is told to reopen the Mini App when Telegram is refused', async () => {
    telegram()
    routes['POST /login'] = refusal(403, 'Telegram is not linked')
    await boot('/', null)
    await shows('Close 21ID and open it again in Telegram.')
    expect(page()).toContain('Telegram is not linked')
    delete window.Telegram
  })
})

describe('an app asking for a sign-in', () => {
  it('sends a visitor to the hosted list of methods', async () => {
    routes['GET /login-info'] = { name: 'Atlas', first_party: false }
    await boot('/signin?challenge=a%20b', null)
    await until(() => replace.mock.calls.length, 'leaves')
    expect(replace).toHaveBeenCalledWith('/auth/login?login_challenge=a%20b')
  })

  it('says when the request is no longer valid', async () => {
    routes['GET /login-info'] = refusal(410, 'Login request expired')
    await boot('/signin?challenge=abc', null)
    await shows('Sign-in request unavailable')
    expect(page()).toContain('Login request expired')
    expect(find('Open 21ID')?.getAttribute('href')).toBe('/')
  })

  it('runs the chosen method on the portal, even inside the Mini App', async () => {
    telegram()
    routes['GET /login-info'] = { name: 'Atlas' }
    await boot('/signin?challenge=abc&method=telegram', null)
    await shows('to continue to Atlas')
    expect(page()).toContain('This way to sign in is unavailable right now.')
    expect(sent('POST', '/login')).toHaveLength(0)
    delete window.Telegram
  })

  it('returns a signed-in student to a first-party app without asking', async () => {
    routes['GET /login-info'] = { name: '21ID Docs', first_party: true }
    sessionStorage.setItem('21id:return', '/card')
    sessionStorage.setItem('21id:return-note', JSON.stringify({ at: Date.now() }))
    await boot('/signin?challenge=abc')
    await until(() => replace.mock.calls.length, 'leaves')
    expect(replace).toHaveBeenCalledWith('/card')
    expect(sent('POST', '/handoff')).toHaveLength(0)
  })

  it('offers another account, which leaves for the hosted sign-in', async () => {
    routes['GET /login-info'] = { name: 'Atlas' }
    routes['POST /handoff'] = refusal(410, 'Expired')
    await boot('/signin?challenge=abc')
    await shows('Expired')
    await click('Use another account')
    expect(replace).toHaveBeenCalledWith('/auth/login?login_challenge=abc')
  })
})

describe('arriving signed in', () => {
  it('goes back to the page that needed the sign-in', async () => {
    sessionStorage.setItem('21id:return', '/scan#code')
    sessionStorage.setItem('21id:return-note', JSON.stringify({ at: Date.now() }))
    await boot('/')
    await until(() => replace.mock.calls.length, 'goes back')
    expect(replace).toHaveBeenCalledWith('/scan#code')
  })

  it.each([
    ['running', 'Your account is being deleted.'],
    ['scheduled', 'Settings'],
  ])('covers Apps and privacy only once a deletion is %s', async (state, expected) => {
    routes['GET /me/deletion'] = { state, nickname: 'sample', scheduled_for: '2027-01-05T10:00:00Z', blockers: [] }
    await boot('/settings/apps')
    await until(() => heading() === expected, expected)
  })

  it('stays on accounts when adding one failed, and the address forgets why', async () => {
    await boot('/settings/accounts?signin=failed')
    await until(() => heading() === 'Settings', 'settings')
    expect(realLocation.search).toBe('')
  })

  it.each([
    ['/search', 'h1'], ['/communities', 'h1'], ['/students/trin', 'h1'], ['/widgets', 'h1'], ['/mini', 'h1'], ['/apps/developer', 'h1'],
    ['/scan', 'h1'], ['/profile/public', 'h1'], ['/settings/preferences', 'h1'], ['/manage', 'h1'],
  ])('opens %s inside the portal', async (address, selector) => {
    await boot(address, { global_admin: address === '/manage' })
    await until(() => document.querySelector(`main#main ${selector}`), address)
    expect(replace).not.toHaveBeenCalled()
  })

  it.each(['/@sample', '/p/0123456789abcdef01234567', '/p/bad', '/verify', '/signed-in'])('shows %s without an account', async address => {
    await boot(address, null)
    await until(() => document.querySelector('h1, [role=alert]'), address)
    expect(document.querySelector('.sidebar')).toBeNull()
    expect(sent('GET', '/me')).toHaveLength(0)
  })
})

describe('welcome steps', () => {
  it('leaves the old welcome address for the profile once done', async () => {
    await boot('/onboarding')
    await until(() => replace.mock.calls.length, 'leaves')
    expect(replace).toHaveBeenCalledWith('/profile')
  })

  it('goes home after skipping them there, even if that could not be recorded', async () => {
    routes['POST /onboarding/complete'] = { steps: [], card_error: null }
    routes['POST /onboarding/finish'] = offline()
    await boot('/onboarding', { onboarding: true })
    await until(() => find('Skip setup'), 'welcome')
    await click('Skip setup')
    await until(() => replace.mock.calls.some(call => call[0] === '/'), 'home')
    expect(sent('POST', '/onboarding/finish')).toHaveLength(1)
  })
})

describe('a change made from settings', () => {
  const signOutDevice = async () => {
    await boot('/settings/security')
    await until(() => find('Sign out', document.querySelector('.settings-sections') ?? document.createElement('div')), 'devices')
    await click('Sign out', document.querySelector('.settings-sections')!)
    await click('Sign out device')
  }

  it('shows why it was refused', async () => {
    routes['DELETE /devices/phone'] = refusal(500, 'Cannot sign that device out')
    await signOutDevice()
    await shows('Cannot sign that device out')
  })

  it('leaves an ended session to its own dialog, which can be closed', async () => {
    routes['DELETE /devices/phone'] = refusal(401, 'Sign in to continue')
    await signOutDevice()
    await shows('Your session has ended')
    expect(document.querySelector('main [role=alert]')?.textContent ?? '').not.toContain('Sign in to continue')
    const expired = [...document.querySelectorAll('dialog')].find(node => node.textContent?.includes('Your session has ended'))!
    await click(expired.querySelector<HTMLElement>('header button')!)
    expect(page()).not.toContain('Your session has ended')
  })

  it('says when the account cannot be read again afterwards', async () => {
    routes['DELETE /devices/phone'] = () => { routes['GET /me'] = refusal(500, 'Account is unavailable'); return { signed_out: false } }
    await signOutDevice()
    await shows('Account is unavailable')
  })

  it('shows sign-in when the change itself ended the session', async () => {
    routes['DELETE /devices/phone'] = () => { routes['GET /me'] = refusal(401, 'Sign in to continue'); return { signed_out: false } }
    await signOutDevice()
    await until(() => !document.querySelector('.sidebar'), 'signed out')
  })

  it('leaves at once when this session was the one signed out', async () => {
    routes['DELETE /devices/phone'] = { signed_out: true }
    await signOutDevice()
    await until(() => leaveSignedOut.mock.calls.length, 'left')
  })

  it('keeps the page when signing out fails', async () => {
    routes['POST /logout'] = refusal(502, 'Sign-out failed')
    await boot('/settings/security')
    await until(() => document.querySelector('.sidebar'), 'portal')
    await click('Sign out', document.querySelector('.sidebar')!)
    await shows('Sign-out failed')
    expect(leaveSignedOut).not.toHaveBeenCalled()
    expect(button('Sign out', document.querySelector('.sidebar')!)).toBeTruthy()
    expect(dialog()).toBeNull()
  })

  it('does not start a second change while one is running', async () => {
    let release!: () => void
    routes['POST /logout'] = () => new Promise(resolve => { release = () => resolve({}) })
    await boot('/settings/security')
    await until(() => document.querySelector('.sidebar'), 'portal')
    const out = button('Sign out', document.querySelector('.sidebar')!)
    out.click()
    out.click()
    await settle()
    expect(sent('POST', '/logout')).toHaveLength(1)
    release()
    await until(() => leaveSignedOut.mock.calls.length, 'left')
    await show(null)
  })
})
