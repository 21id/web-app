// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { Student } from '../api'
import { button, calls, click, dialog, field, find, fire, held, offline, page, refusal, routes, sent, setup, settle, show, shows, submit, type, until, writes } from '../../test/harness'
import { ConnectedApps } from './connected-apps'
import { SearchPage } from './directory'
import { PublicProfile, PublicProfileManager } from './public-profile'
import { StudentPage } from './student'
import { VerificationCode, VerifyStudent } from './verify'

setup()

const student = { id: 'a1', nickname: 'Neo', name: 'Thomas', surname: 'Anderson', photo_url: '/p.jpg' } as Student

describe('a published profile', () => {
  it('shows only safe links and filled modules', async () => {
    routes['GET /p/neo'] = { nickname: 'neo', name: 'Thomas Anderson', stats: { campus: 'Tashkent', wave: 'W1', projects: 2 }, modules: [
      { type: 'social', entries: [{ title: '', url: 'https://github.com/neo' }, { title: 'Bad', url: 'javascript:alert(1)' }, { title: 'Creds', url: 'https://a:b@x.example' }] },
      { type: 'portfolio', entries: [{ title: 'Draft', url: 'not a url', description: 'x' }] },
      { type: 'resume', summary: ' Builder ', link: { title: 'CV', url: 'https://cv.example' } },
      { type: 'stats' },
    ] }
    await show(<PublicProfile id="neo" />)
    await shows('Verified School 21 student')
    expect([...document.querySelectorAll('a')].map(node => node.getAttribute('href'))).toEqual(['https://github.com/neo', 'https://cv.example/'])
    await shows('github.com')
    await shows('Builder')
    await shows('Tashkent')
    expect(page()).not.toContain('Draft')
    expect(document.title).toBe('Thomas Anderson · 21ID')
  })

  it('says why a profile cannot be shown', async () => {
    routes['GET /p/gone'] = refusal(404, 'Profile not found')
    await show(<PublicProfile id="gone" />)
    await shows('Profile not found')
    await show(<PublicProfile key="none" id="" />)
    await shows('This profile link is invalid.')
  })
})

describe('editing the public profile', () => {
  const closed = { settings: { enabled: false, show_name: false, show_photo: false, modules: [] }, stats: { campus: 'T', wave: 'W', projects: 1 } }
  const open = async (data: object = closed) => {
    routes['GET /public-profile'] = data
    routes['PATCH /public-profile'] = call => call.body
    await show(<PublicProfileManager student={student} />)
    await until(() => find('Save changes'), 'editor')
  }
  const publish = () => click(field('Publish my profile'))

  it('publishes with the chosen identity and modules', async () => {
    await open()
    await shows('Nobody can open this page yet.')
    expect(button('Save changes').disabled).toBe(true)
    await publish()
    await click(field('Show my name'))
    await click(field('Show my profile photo'))
    await shows('Thomas Anderson')
    await click('Social links')
    await click('Portfolio')
    await click('Résumé')
    await click('School 21 stats')
    await click('Add link')
    await type(field('Link label'), 'Git')
    await type(field('HTTPS URL'), 'https://github.com/neo')
    await click('Add project')
    const project = button('Remove project').closest('div')!
    await type(field('Project title', project), 'Matrix')
    await type(field('HTTPS URL', project), 'http://insecure.example')
    await type(field('Description', project), 'A world')
    await type(field('Summary'), 'I know kung fu')
    await submit(button('Save changes'))
    await shows('Use HTTPS links without usernames or passwords.')
    expect(writes()).toHaveLength(0)
    await type(field('HTTPS URL', project), 'https://matrix.example')
    await submit(button('Save changes'))
    await shows('Public profile saved.')
    expect(sent('PATCH')[0].account).toBe('a1')
    expect(sent('PATCH')[0].body).toEqual({ enabled: true, show_name: true, show_photo: true, modules: [
      { type: 'social', entries: [{ title: 'Git', url: 'https://github.com/neo' }] },
      { type: 'portfolio', entries: [{ title: 'Matrix', url: 'https://matrix.example', description: 'A world' }] },
      { type: 'resume', summary: 'I know kung fu', link: null },
      { type: 'stats' },
    ] })
    expect(find('Open profile')?.getAttribute('href')).toBe('/@Neo')
  })

  it('reorders and removes modules and entries', async () => {
    await open({ ...closed, settings: { ...closed.settings, enabled: true, modules: [{ type: 'social', entries: [{ title: 'a', url: 'https://a.example' }] }, { type: 'resume', summary: 's', link: { title: 'l', url: 'https://l.example' } }, { type: 'portfolio', entries: [{ title: 'p', url: 'https://p.example', description: '' }] }] } })
    const order = () => [...document.querySelectorAll('.public-module-editor h3')].map(node => node.textContent)
    await click('Move Résumé up')
    expect(order()).toEqual(['Résumé', 'Social links', 'Portfolio'])
    await click('Move Résumé down')
    await shows('Résumé moved to position 2.')
    const handle = document.querySelector<HTMLElement>('[aria-label="Drag Social links to reorder"]')!
    handle.setPointerCapture = () => undefined
    const pointer = (name: string) => fire(handle, Object.assign(new MouseEvent(name, { bubbles: true, button: 0 }), { pointerId: 1, isPrimary: true }))
    document.elementFromPoint = () => document.querySelectorAll('[data-profile-module]')[2]
    await pointer('pointerdown')
    await pointer('pointermove')
    expect(document.querySelector('[data-drop-target]')?.textContent).toContain('Portfolio')
    await pointer('pointerup')
    expect(order()).toEqual(['Résumé', 'Portfolio', 'Social links'])
    await pointer('lostpointercapture')
    await click('Remove link')
    await click('Remove project')
    await click('Remove Résumé')
    await submit(button('Save changes'))
    expect((sent('PATCH')[0].body as { modules: unknown }).modules).toEqual([{ type: 'portfolio', entries: [] }, { type: 'social', entries: [] }])
  })

  it('unpublishes without saving unfinished edits, and reports a refused save', async () => {
    await open({ ...closed, settings: { ...closed.settings, enabled: true } })
    await click('Portfolio')
    await publish()
    routes['PATCH /public-profile'] = refusal(429, 'Too many changes')
    await submit(button('Save changes'))
    await shows('Too many changes')
    expect(sent('PATCH')[0].body).toEqual({ ...closed.settings, enabled: false })
  })

  it('retries a profile that did not load', async () => {
    routes['GET /public-profile'] = offline()
    await show(<PublicProfileManager student={student} />)
    await shows('Failed to fetch')
    routes['GET /public-profile'] = closed
    await click('Try again')
    await shows('Publish my profile')
  })
})

describe('another student’s page', () => {
  const other = { nickname: 'trin', name: 'Trinity', photo_url: null, campus: 'Tashkent', wave: 'W1', parallel: 'core', tribe: null, contacts: { telegram: '@trinity', phone: '+998 (90) 1', other: [{ label: 'Discord', value: 'tri' }] }, can_notify: true, can_request_contact: true, profile_modules: [{ type: 'social', entries: [{ title: 'Site', url: 'https://t.example' }] }, { type: 'stats' }] }

  it('links contacts and sends one message per click', async () => {
    routes['GET /students/trin'] = other
    const slow = held({ id: 'm1', status: 'queued' })
    routes['POST /students/trin/actions'] = slow.route
    await show(<StudentPage account="a1" nickname="trin" />)
    await shows('Core program')
    expect(document.querySelector('a[href="https://t.me/trinity"]')).toBeTruthy()
    expect(document.querySelector('a[href="tel:+998901"]')).toBeTruthy()
    await click('Notify')
    await click('Ask for contact')
    await slow.release()
    expect(sent('POST')).toHaveLength(1)
    expect(sent('POST')[0].body).toEqual({ kind: 'notify' })
    await shows('Notification sent.')
    routes['POST /students/trin/actions'] = { id: 'm2', status: 'queued' }
    await click('Share my contact')
    await shows('Your contact is on its way.')
  })

  it('explains a refused message and where to add contacts', async () => {
    routes['GET /students/trin'] = { ...other, contacts: { telegram: 'x y', phone: null, other: [] } }
    routes['POST /students/trin/actions'] = refusal(409, 'You have nothing to share', 'nothing_to_share')
    await show(<StudentPage account="a1" nickname="trin" />)
    await until(() => find('Share my contact'), 'actions')
    await click('Share my contact')
    await shows('Open contacts')
    expect(find('Open contacts')?.getAttribute('href')).toContain('#contacts')
  })

  it('blocks only after confirmation', async () => {
    routes['GET /students/trin'] = { ...other, can_notify: false, can_request_contact: false, contacts: { telegram: null, phone: null, other: [] } }
    routes['POST /me/blocks'] = { id: 'b1', kind: 'user', blocked_id: 's2', name: 'trin', created_at: '2026-01-01T00:00:00Z' }
    await show(<StudentPage account="a1" nickname="trin" />)
    await shows('You can’t send messages to this student.')
    await shows('No contacts are visible to you yet.')
    await click('Block')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('Block')
    await click('Block', dialog())
    expect(sent('POST', '/me/blocks')[0].body).toEqual({ nickname: 'trin' })
    await shows('Student blocked.')
    expect(sent('GET', '/students/trin')).toHaveLength(2)
  })

  it('tells a missing student from a failed request', async () => {
    routes['GET /students/no'] = refusal(404, 'Not found')
    await show(<StudentPage account="a1" nickname="no" />)
    await shows('Student not found')
    routes['GET /students/trin'] = refusal(500, 'Server error')
    await show(<StudentPage key="b" account="a1" nickname="trin" />)
    await shows('Server error')
    routes['GET /students/trin'] = other
    await click('Retry')
    await shows('Trinity')
  })
})

describe('search', () => {
  const found = { nickname: 'trin', photo_url: null, campus: 'Tashkent', wave: null, parallel: 'intensive', tribe: 'Owls' }

  it('searches as you type, filters, shows more and resets', async () => {
    history.replaceState(null, '', '/search')
    routes['GET /directory/facets'] = { campuses: [{ value: 'Tashkent', count: 2 }], waves: [], tribes: [] }
    routes['GET /directory'] = call => call.query.get('q') === 'zz' ? { items: [], next: null }
      : call.query.get('after') ? { items: [{ ...found, nickname: 'neo' }], next: null } : { items: [found], next: 'c1' }
    await show(<SearchPage account="a1" />)
    await shows('Tashkent · Owls · Intensive')
    await click('Show more')
    await shows('neo')
    expect(document.querySelectorAll('.student-rows li')).toHaveLength(2)
    await type(field('Campus'), 'Tashkent')
    expect(location.search).toBe('?campus=Tashkent')
    await type(field('Nickname, @username or Telegram ID'), 'zz')
    await until(() => page().includes('No students found'), 'empty')
    await click('Reset filters')
    expect(location.search).toBe('')
    await shows('trin')
  })

  it('waits out the search limit and offers a retry for other failures', async () => {
    history.replaceState(null, '', '/search?wave=W9')
    routes['GET /directory/facets'] = refusal(500, 'no facets')
    let tries = 0
    routes['GET /directory'] = () => tries++ ? new Response(JSON.stringify({ message: 'Directory is down' }), { status: 500 }) : new Response(JSON.stringify({ message: 'slow', code: 'rate_limited' }), { status: 429 })
    await show(<SearchPage account="a1" />)
    expect(field('Wave').value).toBe('W9')
    await settle(1200)
    await shows('Directory is down')
    routes['GET /directory'] = { items: [found], next: null }
    await click('Retry')
    await shows('trin')
  })

  it('switches between students and communities in the address', async () => {
    history.replaceState(null, '', '/search')
    routes['GET /directory'] = { items: [], next: null }
    await show(<SearchPage account="a1" />)
    await click('Students')
    await click('Communities')
    expect(location.pathname).toBe('/communities')
    await click('Students')
    expect(location.pathname).toBe('/search')
  })
})

describe('proving you are a student', () => {
  it('reveals a single-use code that expires', async () => {
    routes['POST /verification'] = { url: 'https://app.21id.uz/verify#t', expires_at: new Date(Date.now() + 400).toISOString() }
    await show(<VerificationCode account="a1" />)
    await click('Reveal QR')
    expect(sent('POST')[0].account).toBe('a1')
    await shows('1s')
    await until(() => page().includes('This code has expired.'), 'expired')
    routes['POST /verification'] = refusal(429, 'Wait a moment')
    await click('Reveal QR')
    await shows('Wait a moment')
  })

  it('checks a code only when asked and removes it from the address', async () => {
    history.replaceState(null, '', '/verify#tok')
    routes['POST /verify'] = refusal(410, 'This code was used')
    await show(<VerifyStudent />)
    expect(calls).toHaveLength(0)
    await click('Verify student card')
    await shows('This code was used')
    routes['POST /verify'] = { nickname: 'neo', campus: '', name: '', surname: '', student_id: '' }
    await click('Verify student card')
    await shows('Verified School 21 student')
    expect(sent('POST')[1].body).toEqual({ token: 'tok' })
    expect(location.hash).toBe('')
  })

  it('refuses an empty code', async () => {
    history.replaceState(null, '', '/verify')
    await show(<VerifyStudent />)
    await shows('This verification code is missing or invalid.')
    expect(find('Verify student card')).toBeUndefined()
  })
})

describe('connected apps', () => {
  const grant = { client_id: 'lunch', name: 'Lunch', scopes: ['profile', 'app.pay'], devices: ['Phone'], last_used_at: '2026-01-01T00:00:00Z' }
  const load = (me: object = {}) => {
    routes['GET /me'] = { grants: [grant], signed_in: [{ client_id: 'wiki', name: 'Wiki', scopes: [], granted_at: '2026-01-01T00:00:00Z' }], grants_available: true, ...me }
    routes['GET /me/blocks'] = { items: [] }
    routes['GET /auth/scopes'] = [{ id: 'profile', titles: { en: 'Your profile' } }, { id: 'app.pay', titles: { en: 'Pay' }, provider: { name: 'Bank' } }]
    routes['GET /mini-apps/consents'] = { items: [] }
    routes['GET /connected-apps'] = { items: [{ id: 'lunch', test_client_id: null, name: 'Lunch', icon_url: '', reasons: { profile: 'To greet you' }, notices: true, moderated: false, reported: false }] }
    routes['GET /app-notifications/preference'] = { app_messages: true }
  }

  it('disconnects only after confirmation and can block messages', async () => {
    load()
    vi.mocked(confirm).mockReturnValue(true)
    routes['DELETE /me/connected-apps/lunch'] = refusal(500, 'Could not disconnect')
    routes['POST /me/blocks'] = { id: 'b1', kind: 'user', blocked_id: 's2', name: 'trin', created_at: '2026-01-01T00:00:00Z' }
    await show(<ConnectedApps account="a1" />)
    await until(() => find('Turn off'), 'apps')
    await shows('Signed in only')
    await click('Turn off')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('Turn off')
    await click('Turn off', dialog())
    expect(writes().length).toBe(1)
    await until(() => dialog()?.querySelector('[role=alert]'), 'failure shown')
    await click('Cancel', dialog())
    await click('Block messages')
    expect(writes()).toHaveLength(2)
  })

  it('explains access in plain words, merges a mini-app into its row and sends a report', async () => {
    load({ signed_in: [] })
    routes['GET /mini-apps/consents'] = { items: [
      { id: 'lunch', name: 'Lunch', icon_url: '', granted_at: '2026-01-01T00:00:00Z', scopes: [{ id: 'contacts:read', title: 'Your contacts', description: '', sensitive: true }] },
      { id: 'game', name: 'Game', icon_url: '', granted_at: '2026-01-01T00:00:00Z', scopes: [{ id: 'messages:send', title: 'Send messages', description: '', sensitive: false }] },
    ] }
    routes['POST /apps/lunch/report'] = {}
    routes['DELETE /mini-apps/game/consent'] = {}
    await show(<ConnectedApps account="a1" />)
    await shows('Why: To greet you')
    for (const text of ['What it can see', 'Your contacts', 'Messages to you in Telegram.', 'Messages to other students in your name.']) expect(page()).toContain(text)
    const cards = [...document.querySelectorAll('.connected-card')]
    expect(cards.map(card => card.querySelector('h2')!.textContent)).toEqual(['Lunch', 'Game'])
    await click('Report', cards[0])
    await type(dialog().querySelector('textarea')!, 'It sends spam')
    await submit(dialog().querySelector('textarea')!)
    expect(sent('POST', '/apps/lunch/report')[0].body).toEqual({ reason: 'It sends spam' })
    await shows('Report sent.')
    await click('Turn off', cards[1])
    await click('Turn off', dialog())
    expect(sent('DELETE').map(call => call.path)).toEqual(['/mini-apps/game/consent'])
  })

  it('says when permissions cannot be read, and retries a failed load', async () => {
    load({ grants: [], signed_in: undefined, grants_available: false })
    await show(<ConnectedApps account="a1" />)
    await shows('Permissions are unavailable')
    await click('Try again')
    routes['GET /me'] = refusal(500, 'Down')
    await show(<ConnectedApps key="x" account="a2" />)
    await shows('Try again')
    load({ grants: [], signed_in: [] })
    await click('Try again')
    await shows('No connected apps')
  })
})
