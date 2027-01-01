// @vitest-environment jsdom
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { Save, Student } from '../api'
import { button, click, dialog, field, find, fire, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until, writes } from '../../test/harness'
import { FakeStream, choose, fakeCamera, fakeCanvas, fakeImages, noCamera } from '../../test/media'
import { SignIn, SignInHandoff, TelegramLink, TelegramLogin } from '../auth'
import { ContactsForm } from '../components/contacts-form'
import { EmailCode } from '../components/email-code'
import { AccountNavigation } from '../components/navigation'
import { PhotoCrop } from '../components/photo-crop'
import { PhotoPicker } from '../components/photo-picker'
import { SessionEnded, SignedIn } from '../components/session-ended'
import { CardPhotoDialog } from './card-photo'
import { Onboarding } from './onboarding'
import { ProfilePage } from './profile'
import { EndSessionsDialog, SecurityHistory, BlockedList } from './profile-security'
import { SecuritySettings } from './security'
import { AccountSettings, PreferencesSettings, SettingsLayout } from './settings'
import { SuggestCommunity } from './suggest-community'

setup()

const student = {
  id: 'me', nickname: 'neo', name: 'Thomas', surname: 'Anderson', isic: '', photo_url: '', campus: 'Tashkent', wave: 'W1', phone_number: '',
  public_profile: { enabled: false, url: null }, card: null, communities: [], tribe_logo: '', face_enrolled: false, telegram_linked: false, passkeys: 0,
  accounts: [{ id: 'me', nickname: 'neo', main: true }, { id: 'b 2', nickname: 'trin', main: false }],
  devices: [{ id: 'd/1', label: 'Mozilla/5.0 (iPhone) Safari/604.1', current: false, last_seen: '2026-01-01T00:00:00Z' }, { id: 'd2', label: '', current: true, last_seen: 'bad' }],
} as unknown as Student
const saver = (answer = true) => vi.fn<Save>(async () => answer)
const file = (type = 'image/png', size = 3) => new File([new Uint8Array(size)], 'p.png', { type })
const pick = async (input: HTMLInputElement, value: File) => fire(input, choose(input, value))
const inputs = () => document.querySelectorAll<HTMLInputElement>('input[type=file]')

describe('the email code', () => {
  const start = () => vi.fn<(nickname: string) => Promise<{ id: string; demo_code: string }>>(async () => ({ id: 'c1', demo_code: '000000' }))

  it('sends a code, checks it and completes once', async () => {
    const send = start()
    const verify = vi.fn(async () => undefined)
    const complete = vi.fn()
    await show(<EmailCode editable nickname="" start={send} verify={verify} complete={complete} />)
    await type(document.querySelector('input')!, 'neo')
    await submit(document.querySelector('input')!)
    expect(send).toHaveBeenCalledWith('neo')
    await shows('neo@student.21-school.ru')
    await shows('000000')
    await type(field('Verification code'), '123456')
    await submit(field('Verification code'))
    expect(verify.mock.calls[0].slice(0, 2)).toEqual(['c1', '123456'])
    expect(complete).toHaveBeenCalledTimes(1)
    await click('Use another nickname')
    expect(page()).not.toContain('Verification code')
  })

  it('counts wrong codes, offers a new one when spent, and waits when told to', async () => {
    const send = vi.fn<(nickname: string) => Promise<{ id: string }>>(async () => ({ id: 'c1' }))
    const { RequestError } = await import('../api')
    const verify = vi.fn(async () => { throw new RequestError(400, 'x', 'code_invalid', { attempts_left: 1 }) })
    await show(<EmailCode nickname="neo" start={send} verify={verify} complete={vi.fn()} />)
    await click('Send code')
    await type(field('Verification code'), '111111')
    await submit(field('Verification code'))
    await shows('1')
    expect(field('Verification code').value).toBe('')
    send.mockRejectedValueOnce(new RequestError(429, 'Too fast', 'rate_limited', { retry_after: 120 }))
    await show(<EmailCode key="2" nickname="neo" start={send} verify={verify} complete={vi.fn()} />)
    await click('Send code')
    await shows('New code in 2:00')
    expect(document.querySelector<HTMLButtonElement>('button[type=submit]')!.disabled).toBe(true)
  })
})

describe('Telegram', () => {
  const login = (auth: (options: unknown, done: (user: unknown) => void) => void) => Object.assign(window, { Telegram: { Login: { auth } } })
  const reset = () => { delete (window as { Telegram?: unknown }).Telegram }

  it('signs in through the window, and says when it was closed or blocked', async () => {
    let answer: unknown = false
    login((_options, done) => done(answer))
    routes['GET /config'] = { telegram_bot_id: '42' }
    const signIn = vi.fn(async () => undefined)
    await show(<TelegramLogin label="Sign in with Telegram" signIn={signIn} />)
    await click('Sign in with Telegram')
    await shows('Telegram sign-in was cancelled.')
    answer = { id: 1 }
    await click('Sign in with Telegram')
    expect(signIn).toHaveBeenCalledWith({ id: 1 })
    const open = window.open
    window.open = () => null
    login(() => { window.open('x') })
    await show(<TelegramLogin key="2" label="Sign in with Telegram" signIn={signIn} />)
    await until(() => !button('Sign in with Telegram').disabled, 'ready')
    await click('Sign in with Telegram')
    await shows('Allow pop-ups for this site, then try again.')
    window.open = open
    reset()
  })

  it('hides or explains itself when it cannot be used', async () => {
    login(() => undefined)
    routes['GET /config'] = {}
    await show(<TelegramLogin label="Sign in with Telegram" signIn={vi.fn()} />)
    expect(find('Sign in with Telegram')).toBeUndefined()
    routes['GET /config'] = offline()
    await show(<TelegramLogin key="3" label="Sign in with Telegram" signIn={vi.fn()} />)
    await shows('Telegram login is unavailable.')
    reset()
  })

  it('makes a link to the bot that expires', async () => {
    routes['POST /telegram-link'] = refusal(429, 'Too many links')
    await show(<TelegramLink account="me" />)
    await click('Link Telegram')
    await shows('Too many links')
    routes['POST /telegram-link'] = { url: 'https://t.me/bot?start=x', expires_at: new Date(Date.now() + 700).toISOString() }
    await click('Link Telegram')
    await shows('Link expires in 0:01')
    expect(find('Open 21ID bot')?.getAttribute('href')).toBe('https://t.me/bot?start=x')
    await until(() => find('Link Telegram'), 'expired')
  })
})

describe('the hosted sign-in methods', () => {
  const view = (method: 'email' | 'face' | 'passkey' | 'id_card' | 'telegram', extra: object = {}) =>
    <SignIn method={method} challenge="c h" appName="Lunch" complete={vi.fn(async () => undefined)} error="" {...extra} />

  it('signs in with a school email code', async () => {
    history.replaceState(null, '', '/signin#nickname=neo')
    routes['POST /email/start'] = { id: 'e1' }
    routes['POST /email/verify'] = { status: 'ready' }
    const complete = vi.fn(async () => undefined)
    await show(view('email', { complete }))
    await shows('to continue to Lunch')
    expect(find('Other ways to sign in')?.getAttribute('href')).toBe('/auth/login?login_challenge=c%20h')
    await click('Send code')
    await type(field('Verification code'), '123456')
    await submit(field('Verification code'))
    expect(sent('POST', '/email/start')[0].body).toEqual({ nickname: 'neo' })
    expect(complete).toHaveBeenCalled()
  })

  it('lets a face sign-in fall back to the nickname', async () => {
    noCamera()
    await show(view('face', { faceAvailable: true }))
    await click('Use my nickname instead')
    await type(document.querySelector('input')!, 'neo')
    await submit(document.querySelector('input')!)
    await shows('This browser cannot open the camera')
  })

  it.each(['face', 'passkey', 'id_card'] as const)('says %s is unavailable where it is not set up', async method => {
    await show(view(method))
    await shows('This way to sign in is unavailable right now.')
  })

  it('shows the offered button, or why it cannot', async () => {
    await show(view('passkey', { hardware: true, error: 'Refused' }))
    expect(find('Sign in with a passkey')).toBeTruthy()
    await shows('Refused')
  })
})

describe('handing the session to an app', () => {
  const handoff = (chosen: boolean, switchAccount = vi.fn(), account = student) => <SignInHandoff student={account} challenge="ch" appName="Lunch" chosen={chosen} switchAccount={switchAccount} />

  it('makes the picked account active and posts its token', async () => {
    const submitted = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => undefined)
    routes['POST /accounts/b%202/main'] = {}
    routes['POST /handoff'] = { token: 't0k' }
    const other = vi.fn()
    await show(handoff(false, other))
    expect(writes()).toHaveLength(0)
    await click('Use another account')
    expect(other).toHaveBeenCalled()
    await click(document.querySelector<HTMLElement>('input[value="b 2"]')!)
    await click('Continue')
    expect(sent('POST', '/handoff')[0].account).toBe('b 2')
    expect(sent('POST', '/handoff')[0].body).toEqual({ challenge: 'ch' })
    expect(submitted).toHaveBeenCalled()
    expect(document.querySelector<HTMLInputElement>('input[name=token]')!.value).toBe('t0k')
  })

  it('goes on alone with one account and shows why it could not', async () => {
    routes['POST /handoff'] = refusal(410, 'This sign-in request expired')
    await show(handoff(true))
    await shows('This sign-in request expired')
    expect(sent('POST', '/handoff')).toHaveLength(1)
    routes['POST /handoff'] = { token: 'x' }
    vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => undefined)
    await click('Continue')
    expect(sent('POST', '/handoff')).toHaveLength(2)
  })
})

describe('an ended session', () => {
  it('goes on for the same student and reloads for another', async () => {
    const reload = vi.fn()
    vi.stubGlobal('location', { ...window.location, reload })
    routes['GET /me'] = refusal(401, 'Sign in')
    const resumed = vi.fn()
    await show(<SessionEnded account="me" resumed={resumed} close={vi.fn()} />)
    await click(button('Sign in again'))
    await fire(window, new Event('focus'))
    expect(resumed).not.toHaveBeenCalled()
    routes['GET /me'] = { id: 'me' }
    await fire(document, new Event('visibilitychange'))
    expect(resumed).toHaveBeenCalledWith({ id: 'me' })
    routes['GET /me'] = { id: 'other' }
    await fire(window, new Event('focus'))
    expect(reload).toHaveBeenCalled()
  })

  it('can only be closed inside Telegram, and the sign-in tab closes itself', async () => {
    const close = vi.fn()
    Object.assign(window, { Telegram: { WebApp: { initData: 'x', close } } })
    await show(<SessionEnded account="me" resumed={vi.fn()} close={vi.fn()} />)
    await click('Close 21ID')
    expect(close).toHaveBeenCalled()
    delete (window as { Telegram?: unknown }).Telegram
    const shut = vi.spyOn(window, 'close').mockImplementation(() => undefined)
    await show(<SignedIn />)
    expect(shut).toHaveBeenCalled()
  })
})

describe('account settings', () => {
  it('switches and removes accounts, keeping the dialog when it fails', async () => {
    const save = saver(false)
    await show(<AccountSettings student={student} save={save} busy={false} error="" signInCode="account_limit" />)
    await shows('You already have 8 linked accounts.')
    await click('Switch')
    expect(save).toHaveBeenLastCalledWith('/accounts/b%202/main', 'POST', {})
    await click('Remove trin')
    await click('Cancel', dialog())
    expect(save).toHaveBeenCalledTimes(1)
    await click('Remove trin')
    await click('Remove account')
    expect(save).toHaveBeenLastCalledWith('/accounts/b%202', 'DELETE')
    expect(dialog()).toBeTruthy()
    save.mockResolvedValue(true)
    await click('Remove account')
    expect(document.querySelector('dialog')).toBeNull()
    await show(<AccountSettings student={student} save={save} busy={false} error="" signInCode="cancelled" />)
    await shows('No account was added.')
    await show(<AccountSettings student={student} save={save} busy={false} error="" signInCode="odd" />)
    await shows('The account was not added.')
  })

  it('changes the language and theme, and signs out', async () => {
    const save = saver()
    const signOut = vi.fn()
    await show(<SettingsLayout page="preferences" signOut={signOut} busy={false}><PreferencesSettings student={student} save={save} busy={false} error="" /></SettingsLayout>)
    expect(document.title).toBe('Preferences · Settings · 21ID')
    await click('Dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    await click('Sign out')
    expect(signOut).toHaveBeenCalled()
    await type(document.querySelector('select')!, 'ru')
    expect(save).toHaveBeenCalledWith('/me/language', 'PATCH', { language: 'ru' })
  })
})

describe('security settings', () => {
  const secure = (save: Save, extra: Partial<Student> = {}, props: object = {}) =>
    <SecuritySettings student={{ ...student, ...extra }} save={save} reload={vi.fn(async () => undefined)} busy={false} error="" {...props} />
  const events = () => { routes['GET /me/security-events'] = { items: [], next: null } }

  it('signs out one device or every session only after confirmation', async () => {
    events()
    const save = saver()
    await show(secure(save))
    await shows('Unknown device')
    await shows('This device')
    await click('Sign out')
    await click('Cancel', dialog())
    expect(save).not.toHaveBeenCalled()
    await click('Sign out')
    await click('Sign out device')
    expect(save).toHaveBeenCalledWith('/devices/d%2F1', 'DELETE')
    expect(document.querySelector('dialog')).toBeNull()
    await click('End all sessions')
    await click('End all sessions', dialog())
    expect(save).toHaveBeenLastCalledWith('/me/sessions/end', 'POST')
  })

  it('removes Face ID only after confirmation and turns on developer mode', async () => {
    events()
    routes['GET /face/room'] = { enabled: true }
    const save = saver()
    await show(secure(save, { face_enrolled: true, telegram_linked: true, devices: [] }, { faceAvailable: true }))
    await shows('No active devices')
    await click('Remove')
    await click('Cancel', dialog())
    expect(save).not.toHaveBeenCalled()
    await click('Remove')
    await click('Remove Face ID', dialog())
    expect(save).toHaveBeenCalledWith('/face', 'DELETE')
    const developer = document.querySelector<HTMLElement>('[aria-label="Developer mode"]')!
    await click(developer)
    expect(developer.getAttribute('aria-checked')).toBe('true')
    await click(developer)
    expect(localStorage.length).toBe(0)
  })

  it('sets up Face ID from the row, and offers practice where it is only a demo', async () => {
    events()
    routes['GET /face/room'] = { enabled: true, choice: null }
    noCamera()
    await show(secure(saver(), {}, { faceAvailable: true }))
    await click('Set up')
    await click('Agree to use Face ID')
    await shows('This browser cannot open the camera')
    await click('Cancel', dialog())
    await show(<SecuritySettings key="p" student={student} save={saver()} reload={vi.fn()} busy={false} error="" facePractice />)
    await click('Try practice')
    await click('Start camera practice')
    await shows('Practice only.')
  })

  it('pages the history and retries it', async () => {
    const event = { id: 'e1', at: '2026-01-01T00:00:00Z', action: 'auth.sign_in', outcome: 'denied', method: 'passkey', ip: '10.0.0.1', user_agent: 'Mozilla/5.0 (iPhone) Safari/604.1' }
    routes['GET /me/security-events'] = offline()
    await show(<SecurityHistory account="me" />)
    await shows('Failed to fetch')
    routes['GET /me/security-events'] = call => call.query.get('after') ? { items: [{ ...event, id: 'e2', outcome: 'failed' }], next: null } : { items: [event], next: 'n1' }
    await click('Try again')
    await shows('Blocked')
    await click('Show more')
    await shows('Failed')
    expect(sent('GET').at(-1)!.query.get('after')).toBe('n1')
  })

  it('unblocks and reports failures', async () => {
    routes['GET /me/blocks'] = refusal(500, 'Down')
    const changed = vi.fn()
    await show(<BlockedList account="me" changed={changed} />)
    await shows('Down')
    routes['GET /me/blocks'] = { items: [{ id: 'b/1', kind: 'user', name: 'smith', blocked_id: 's1', created_at: '2026-01-01T00:00:00Z' }, { id: 'b2', kind: 'app', name: 'Spam', blocked_id: 'a1', created_at: '2026-01-01T00:00:00Z' }] }
    await click('Try again')
    routes['DELETE /me/blocks/b%2F1'] = {}
    routes['DELETE /me/blocks/b2'] = refusal(500, 'Cannot unblock')
    await click('Unblock')
    expect(page()).not.toContain('smith')
    expect(changed).toHaveBeenCalled()
    await click('Unblock')
    await shows('Cannot unblock')
  })

  it('keeps the dialog open when ending sessions fails', async () => {
    const close = vi.fn()
    await show(<EndSessionsDialog save={saver(false)} busy={false} error="Not ended" close={close} />)
    await click('End all sessions')
    expect(close).not.toHaveBeenCalled()
    await shows('Not ended')
  })
})

describe('contacts and suggestions', () => {
  it('suggests a community', async () => {
    routes['POST /communities/suggestions'] = refusal(429, 'Too many suggestions')
    await show(<SuggestCommunity account="me" />)
    await click('Suggest a community')
    await type(field('Community name'), ' Robots ')
    await type(field('Telegram link'), 'https://t.me/robots')
    await submit(button('Send'))
    await shows('Too many suggestions')
    routes['POST /communities/suggestions'] = {}
    await submit(button('Send'))
    await shows('An admin will review your suggestion.')
    expect(sent('POST')[1].body).toEqual({ title: 'Robots', link: 'https://t.me/robots', note: '' })
  })

  it('loads contacts, saves them and reports a refused save', async () => {
    routes['GET /me/contacts'] = offline()
    await show(<ContactsForm account="me" submitLabel="Save contacts" saved={vi.fn()} />)
    await shows('Failed to fetch')
    routes['GET /me/contacts'] = { telegram: 'neo', phone: '', other: [], sharing: { telegram: 'students', phone: 'nobody', other: 'nobody' } }
    const saved = vi.fn()
    await show(<ContactsForm key="2" account="me" submitLabel="Save contacts" saved={saved} />)
    await until(() => find('Save contacts'), 'form')
    await click('Add contact')
    await type(field('Name of contact'), 'Discord')
    await type(field('Link or username'), 'neo')
    await click(document.querySelector<HTMLElement>('[aria-label="Who can see other contacts"]')!)
    await type(document.querySelector('input[type=tel]')!, '+998901234567')
    routes['PATCH /me/contacts'] = refusal(429, 'Too many changes')
    await submit(button('Save contacts'))
    await shows('Too many changes')
    expect(saved).not.toHaveBeenCalled()
    routes['PATCH /me/contacts'] = { telegram: 'neo', phone: '', other: [], sharing: { telegram: 'nobody', phone: 'nobody', other: 'nobody' } }
    await submit(button('Save contacts'))
    expect(saved).toHaveBeenCalled()
    await shows('Saved')
    expect(sent('PATCH')[0].body).toMatchObject({ other: [{ label: 'Discord', value: 'neo' }], sharing: { other: 'students' } })
  })
})

describe('the profile page', () => {
  const page_ = (save: Save, extra: Partial<Student> = {}) => <ProfilePage student={{ ...student, ...extra }} save={save} reload={vi.fn(async () => undefined)} busy={false} error="" faceAvailable hardware />

  it('shows contacts and visibility and edits personal data', async () => {
    routes['GET /school/tribes'] = { membership: { id: '1', name: 'Owls' } }
    routes['GET /me/contacts'] = { telegram: 'neo', phone: '+1', other: [{ label: 'Discord', value: 'n' }], sharing: { telegram: 'students', phone: 'nobody', other: 'nobody' } }
    const save = saver()
    await show(page_(save, { passkeys: 2, public_profile: { enabled: true, url: 'https://21id.uz/neo' } }))
    await shows('Owls')
    await shows('@neo')
    await shows('Visible to students')
    await shows('Added: 2')
    await shows('21id.uz/neo')
    await click('Edit')
    await type(field('ISIC'), ' S123 ')
    await submit(field('ISIC'))
    expect(save).toHaveBeenCalledWith('/me', 'PATCH', { name: 'Thomas', surname: 'Anderson', isic: 'S123' })
    await click('Edit contacts')
    await click('Close', dialog())
    await click('Change photo')
    await shows('JPEG, PNG or WebP, up to 5 MiB.')
  })

  it('retries contacts that did not load', async () => {
    routes['GET /school/tribes'] = refusal(500, 'x')
    routes['GET /me/contacts'] = refusal(500, 'Contacts are down')
    await show(page_(saver(), { face_enrolled: true }))
    await shows('Contacts are down')
    routes['GET /me/contacts'] = { telegram: '', phone: '', other: [], sharing: { telegram: 'nobody', phone: 'nobody', other: 'nobody' } }
    await click('Try again')
    await shows('Not set')
  })
})

describe('choosing a photo', () => {
  function Picker({ save }: { save: Save }) {
    const [done, setDone] = useState(false)
    return done ? <p>saved</p> : <PhotoPicker save={save} busy={false} error="" done={() => setDone(true)} />
  }

  it('refuses a wrong file, then crops and uploads a right one', async () => {
    fakeImages(1200, 800)
    const context = fakeCanvas()
    const save = saver(false)
    noCamera()
    await show(<Picker save={save} />)
    await pick(inputs()[0], file('image/gif'))
    await shows('Choose a JPEG, PNG or WebP photo.')
    await pick(inputs()[0], file('image/png', 6 * 1024 * 1024))
    await shows('Choose a photo up to 5 MiB.')
    await pick(inputs()[0], file())
    await until(() => find('Save photo') && !button('Save photo').disabled, 'loaded')
    await type(field('Zoom'), '2')
    await type(field('Horizontal position'), '0')
    await type(field('Vertical position'), '100')
    const preview = document.querySelector<HTMLElement>('.crop-preview')!
    preview.setPointerCapture = () => undefined
    Object.defineProperty(preview, 'clientWidth', { configurable: true, value: 400 })
    const pointer = (name: string, x: number, y: number) => fire(preview, Object.assign(new MouseEvent(name, { bubbles: true, clientX: x, clientY: y }), { pointerId: 1 }))
    await pointer('pointerdown', 0, 0)
    await pointer('pointermove', -4000, 4000)
    expect(field('Horizontal position').value).toBe('100')
    expect(field('Vertical position').value).toBe('0')
    await pointer('lostpointercapture', 0, 0)
    await click('Save photo')
    expect(save.mock.calls[0].slice(0, 2)).toEqual(['/photo', 'POST'])
    expect((save.mock.calls[0][2] as FormData).get('file')).toBeTruthy()
    expect(context.drawImage).toHaveBeenCalled()
    save.mockResolvedValue(true)
    await click('Save photo')
    await shows('saved')
  })

  it('takes a photo with the camera and can retake it', async () => {
    const stream = new FakeStream()
    fakeCamera(async () => stream)
    fakeImages(800, 800)
    fakeCanvas()
    await show(<Picker save={saver()} />)
    await click('Take a photo')
    await fire(document.querySelector('video')!, new Event('canplay'))
    await click('Use camera photo')
    await until(() => find('Retake photo'), 'crop')
    expect(stream.stopped).toBe(true)
    await click('Retake photo')
    await click('Close camera')
    expect(document.querySelector('video')).toBeNull()
  })

  it('says when the camera or the picture cannot be opened', async () => {
    fakeCamera(async () => { throw new Error('no') })
    fakeImages(1, 1, async () => { throw new Error('bad') })
    await show(<Picker save={saver()} />)
    await click('Take a photo')
    await shows('Unable to open your camera.')
    await pick(inputs()[0], file())
    await shows('This photo could not be opened.')
    await click('Choose another')
    expect(find('Upload photo')).toBeTruthy()
  })

  it('reports a picture that cannot be prepared', async () => {
    fakeImages(100, 100)
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
    await show(<PhotoCrop file={file()} busy={false} cancel={vi.fn()} save={vi.fn()} />)
    await click('Save photo')
    await shows('Unable to prepare this photo.')
  })

  const rules = { min_width: 600, min_height: 800, ratio: '3:4', max_bytes: 10, formats: ['image/jpeg'] }

  it('uploads a print photo and shows why the server refused it', async () => {
    fakeImages(1200, 1600)
    fakeCanvas()
    noCamera()
    routes['PUT /issuance/photo'] = refusal(422, 'No face found')
    const saved = vi.fn()
    await show(<CardPhotoDialog account="me" rules={rules} saved={saved} close={vi.fn()} />)
    await pick(inputs()[0], file('image/jpeg', 20))
    await shows('Choose a photo up to 5 MiB.')
    await pick(inputs()[0], file('image/png'))
    await shows('Choose a JPEG, PNG or WebP photo.')
    await pick(inputs()[0], file('image/jpeg'))
    await click('Save photo')
    await shows('No face found')
    routes['PUT /issuance/photo'] = { version: 'v2', missing: [], photo_rules: {} }
    await click('Save photo')
    expect(saved).toHaveBeenCalledWith({ version: 'v2', missing: [], photo_rules: {} })
    expect(sent('PUT')[0].account).toBe('me')
  })

  it('refuses to print a small photo and retakes a camera one', async () => {
    fakeImages(300, 400)
    fakeCanvas()
    fakeCamera()
    await show(<CardPhotoDialog account="me" rules={rules} saved={vi.fn()} close={vi.fn()} />)
    await click('Take a photo', dialog())
    await click('Close camera')
    await click('Take a photo', dialog())
    await fire(document.querySelector('video')!, new Event('canplay'))
    await click('Use camera photo')
    await shows('This photo is too small to print sharply')
    expect(button('Save photo').disabled).toBe(true)
    await click('Retake photo')
    expect(document.querySelector('video')).toBeTruthy()
  })
})

describe('navigation', () => {
  it('opens the More sheet and signs out from it', async () => {
    const signOut = vi.fn()
    await show(<AccountNavigation path="/students/trin" student={{ ...student, global_admin: true }} signOut={signOut} />)
    await click(document.querySelector<HTMLElement>('button.mobile-nav-item')!)
    expect(dialog().textContent).toContain('Administration')
    await click('Sign out', dialog())
    expect(signOut).toHaveBeenCalled()
    await click('Close', dialog())
    await show(<AccountNavigation path="/admin/sign-ins" student={{ ...student, global_admin: true }} />)
    expect(document.querySelector('.sidebar-nav [aria-current=page]')?.textContent).toBe('Students')
  })
})

describe('first sign-in', () => {
  const welcome = (save: Save, done: () => void, extra: object = {}, props: object = {}) =>
    <Onboarding student={{ ...student, ...extra }} save={save} reload={vi.fn(async () => undefined)} busy={false} error="" done={done} {...props} />
  const step = () => document.querySelector('h1')!.textContent

  it('walks every step, saving only what changed', async () => {
    routes['GET /me/contacts'] = { telegram: '', phone: '', other: [], sharing: { telegram: 'nobody', phone: 'nobody', other: 'nobody' } }
    routes['PATCH /me/contacts'] = { telegram: '', phone: '', other: [], sharing: { telegram: 'nobody', phone: 'nobody', other: 'nobody' } }
    routes['POST /hardware/devices'] = { devices: [] }
    routes['GET /face/room'] = { choice: null }
    noCamera()
    const save = saver()
    const done = vi.fn()
    await show(welcome(save, done, { card: { student_id: '1', document: 'D' }, photo_url: '/p.jpg' }, { hardware: true, faceAvailable: true }))
    await click('Continue')
    expect(step()).toBe('Check your name')
    await click('Back')
    await click('Continue')
    await submit(field('Given name'))
    expect(save).not.toHaveBeenCalled()
    await until(() => find('Save and continue'), 'contacts')
    await submit(button('Save and continue'))
    await until(() => step() === 'Sign in faster next time', 'sign-in step')
    await click('Set up')
    await click('Close', dialog())
    await click('Continue')
    await shows('Your digital card is ready')
    await click('Start using 21ID')
    expect(done).toHaveBeenCalled()
  })

  it('saves a corrected name and skips the rest', async () => {
    localStorage.setItem('21id:welcome:me', 'name')
    const save = saver()
    const done = vi.fn()
    await show(welcome(save, done, { card: { student_id: '1', document: 'D' }, telegram_linked: true }))
    await type(field('Surname'), 'Reeves')
    await submit(field('Surname'))
    expect(save).toHaveBeenCalledWith('/me', 'PATCH', { name: 'Thomas', surname: 'Reeves', isic: '' })
    await click('Skip setup')
    expect(done).toHaveBeenCalled()
  })
})

describe('a later page of the security history', () => {
  it('keeps what was shown when it fails and asks for the same page again', async () => {
    const event = { id: 'e1', at: '2026-01-01T00:00:00Z', action: 'login', outcome: 'success', method: 'unlisted-way', ip: null, user_agent: null }
    routes['GET /me/security-events'] = { items: [event], next: 'n1' }
    await show(<SecurityHistory account="me" />)
    await shows('unlisted-way')
    routes['GET /me/security-events'] = offline()
    await click('Show more')
    expect(page()).toContain('unlisted-way')
    routes['GET /me/security-events'] = { items: [{ ...event, id: 'e2', method: null }], next: null }
    await click('Try again')
    expect(sent('GET', '/me/security-events').at(-1)!.query.get('after')).toBe('n1')
    expect(find('Show more')).toBeUndefined()
  })
})
