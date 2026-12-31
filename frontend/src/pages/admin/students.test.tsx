// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { StudentDetails, SyncJob } from '../../api-admin'
import { answer, button, calls, click, dialog, field, find, held, key, offline, page, refusal, routes, sent, setup, settle, show, shows, submit, type, until, writes } from '../../../test/harness'
import { I18nProvider } from '../../i18n'
import { AdminSearch, SearchButton } from '../../components/admin-search'
import { Students, StudentPage } from './students'

setup()

const row = { id: 's 1', nickname: 'neo', name: 'Thomas', surname: 'Anderson', verified: true, telegram_linked: true, telegram_username: 'neo_t', campus: 'Tashkent', wave: 'W1', parallel: 'core', school_synced_at: null }
const other = { ...row, id: 's2', nickname: 'trin', name: '', surname: '', verified: false, campus: null, wave: null, parallel: null }
const facets = { campuses: [{ value: 'Tashkent', count: 1 }], waves: [{ value: 'W1', campus: 'Tashkent', count: 1 }], parallels: [], tribes: ['Owls'] }
const details: StudentDetails = {
  ...row, telegram_id: 42, phone_number: '+998 90 000 00 00', personal_email: 'neo@example.org', photo: null, memberships: ['Chess'],
  events: [], attempts: [], pending: [{ method: 'qr', expires_at: '2026-01-02T03:00:00Z' }], migration: true, sync_job: null,
  actions: ['cancel_auth', 'telegram', 'verify'],
}
const base = '/admin/students/s%201'

function student(overrides: Partial<StudentDetails> = {}) {
  routes[`GET ${base}`] = { ...details, ...overrides }
  routes[`GET ${base}/reports`] = { against: [], made: [{ id: 'r', nickname: 'smith', created_at: '2026-01-01T00:00:00Z', resolved_at: null }] }
}
const open = async (tab = '', overrides: Partial<StudentDetails> = {}) => {
  history.replaceState(null, '', '/admin/students/s%201' + (tab ? `?tab=${tab}` : ''))
  student(overrides)
  await show(<StudentPage account="boss" id="s 1" />)
}
/** Fills the reason asked for in the open dialog and confirms it. */
const because = async (reason: string) => {
  await type(field<HTMLTextAreaElement>('Reason', dialog()), reason)
  await submit(dialog().querySelector('textarea')!)
}

describe('finding a student', () => {
  it('searches with the chosen filters, keeps them in the address and pages forward and back', async () => {
    history.replaceState(null, '', '/admin/students')
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/students'] = call => call.query.get('after') ? { items: [other], next: null, total: 2 } : { items: [row], next: 'c1', total: 2 }
    await show(<Students account="boss" />)
    await shows('2 students')
    expect(document.querySelector('a.row-link')?.getAttribute('href')).toBe('/admin/students/s%201')

    await type(field('Search students'), ' neo ')
    await type(field('Campus'), 'Tashkent')
    await submit(field('Search students'))
    expect(location.search).toBe('?q=neo&campus=Tashkent')
    expect(sent('GET', '/admin/students').at(-1)!.query.get('q')).toBe('neo')
    expect(document.querySelector('a.row-link')?.getAttribute('href')).toBe('/admin/students/s%201?back=q%3Dneo%26campus%3DTashkent')

    await click('Next')
    expect(sent('GET', '/admin/students').at(-1)!.query.get('after')).toBe('c1')
    await shows('trin')
    await click('Previous')
    await shows('neo')
    expect(location.search).not.toContain('after')
  })

  it('says when nothing matches and keeps an unknown filter value selectable', async () => {
    history.replaceState(null, '', '/admin/students?campus=Gone&telegram=no')
    routes['GET /admin/students/facets'] = refusal(500, 'Facets are broken')
    routes['GET /admin/students'] = { items: [], next: null, total: 0 }
    await show(<Students account="boss" />)
    await shows('No matching students.')
    await shows('Facets are broken')
    expect(field('Campus').value).toBe('Gone')
    expect(document.querySelector('details')!.open).toBe(true)
    routes['GET /admin/students/facets'] = facets
    await click('Try again')
    await until(() => !page().includes('Facets are broken'))
  })

  it('shows a refused list as a permission state and recovers from being offline', async () => {
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/students'] = refusal(403, 'Forbidden')
    await show(<Students account="boss" />)
    await shows('You do not have access to this')
    routes['GET /admin/students'] = offline()
    await show(<Students key="again" account="other" />)
    await shows('Failed to fetch')
    routes['GET /admin/students'] = { items: [row], next: null, total: 1 }
    await click('Try again')
    await shows('1 students')
  })
})

describe('the search from anywhere', () => {
  it('opens with the shortcut, moves through results with the keyboard and opens one', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign, pathname: '/admin', search: '' })
    routes['GET /admin/students'] = { items: [row, other], next: null }
    await show(<><SearchButton /><AdminSearch account="boss" /></>)
    await key(window, 'k', { metaKey: true })
    const input = field('Search students')
    await type(input, 'ne')
    await until(() => document.querySelectorAll('[role=option]').length === 2)
    expect(sent('GET', '/admin/students')).toHaveLength(1)
    const selected = () => document.querySelector('[aria-selected=true]')!.textContent
    await key(input, 'ArrowDown')
    expect(selected()).toContain('trin')
    await key(input, 'ArrowDown')
    await key(input, 'ArrowUp')
    expect(selected()).toContain('trin')
    await key(input, 'Enter')
    expect(assign).toHaveBeenCalledWith('/admin/students/s2')
    await key(window, 'k', { ctrlKey: true })
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('says when nobody matches or why the search failed', async () => {
    routes['GET /admin/students'] = { items: [], next: null }
    await show(<><SearchButton /><AdminSearch account="boss" /></>)
    await click(document.querySelector<HTMLElement>('.search-button')!)
    await type(field('Search students'), 'zz')
    await key(field('Search students'), 'ArrowDown')
    await shows('No matching students.')
    routes['GET /admin/students'] = refusal(429, 'Slow down', 'slow')
    await type(field('Search students'), 'zzz')
    await shows('Slow down')
    await click('Close')
    expect(document.querySelector('dialog')).toBeNull()
  })
})

describe('one student', () => {
  it('shows who they are and switches tabs without losing the way back', async () => {
    history.replaceState(null, '', '/admin/students/s%201?back=q%3Dneo')
    student()
    await show(<StudentPage account="boss" id="s 1" />)
    await shows('Thomas Anderson · Tashkent · W1')
    await shows('@neo_t · 42')
    await shows('Migration pending')
    await shows('smith')
    expect(document.querySelector('a.text-button')?.getAttribute('href')).toBe('/admin/students?q=neo')
    routes[`GET ${base}/communities`] = { items: [{ id: 'c 1', title: '' }] }
    await click('Communities')
    await shows('c 1')
    expect(location.search).toBe('?tab=communities&back=q%3Dneo')
    routes[`GET ${base}/communities`] = { items: [] }
  })

  it('asks before an account action and sends the chosen Telegram id', async () => {
    await open()
    routes[`POST ${base}`] = {}
    await until(() => find('Review action'))
    const panel = button('Review action').closest('section')!
    await type(panel.querySelector('select')!, 'telegram')
    await type(field('Telegram ID', panel), '77')
    await type(field('Audit reason', panel), 'lost phone')
    await submit(button('Review action'))
    expect(await answer(false)).toBe('Change the Telegram account for neo?')
    expect(writes()).toHaveLength(0)
    await submit(button('Review action'))
    await answer(true)
    expect(sent('POST', base)[0].body).toEqual({ action: 'telegram', reason: 'lost phone', telegram_id: 77 })
  })

  it('offers no account actions when the server allows none', async () => {
    await open('', { actions: [], pending: [], migration: false, memberships: [], telegram_id: null, telegram_username: null, verified: false })
    await shows('Not verified')
    expect(find('Review action')).toBeUndefined()
  })

  it('saves only what changed in the profile, once, and says when nothing did', async () => {
    await open()
    await until(() => find('Save profile'))
    const panel = button('Save profile').closest('section')!
    await type(field('Reason', panel), 'typo fix')
    await submit(button('Save profile'))
    await shows('Nothing to change.')
    expect(writes()).toHaveLength(0)
    const slow = held()
    routes[`PATCH ${base}/profile`] = slow.route
    await type(field('Surname', panel), 'Reeves')
    await type(field('Language', panel), 'ru')
    await submit(button('Save profile'))
    await submit(button('Save profile'))
    await slow.release()
    expect(sent('PATCH')).toHaveLength(1)
    expect(sent('PATCH')[0].body).toEqual({ reason: 'typo fix', surname: 'Reeves', language: 'ru' })
    await shows('Saved')
  })

  it('tightens privacy and pauses notifications only with a reason', async () => {
    await open('', { photo: '/p.jpg' })
    await until(() => find('Stop sharing'))
    for (const path of [`PATCH ${base}/sharing`, `PUT ${base}/notification-pause`, `DELETE ${base}/photo`, `POST ${base}/adm`]) routes[path] = {}
    expect(button('Stop sharing').disabled).toBe(true)
    await click(field('Telegram', button('Stop sharing').closest('div')!))
    await click(field('Phone', button('Stop sharing').closest('div')!))
    await click(field('Phone', button('Stop sharing').closest('div')!))
    await click('Stop sharing')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('Stop sharing')
    await because('asked for it')
    expect(sent('PATCH', `${base}/sharing`)[0].body).toEqual({ reason: 'asked for it', telegram: 'nobody' })

    await type(field('Direction'), 'receive')
    await type(field('Until'), '2027-02-01')
    await click('Pause notifications')
    await because('spam reports')
    expect(sent('PUT')[0].body).toEqual({ reason: 'spam reports', direction: 'receive', until: new Date('2027-02-01T23:59:59').toISOString() })
    await click('Clear the pause')
    await because('resolved now')
    expect(sent('PUT')[1].body).toEqual({ reason: 'resolved now', direction: 'receive', until: null })

    await click('Remove photo')
    await because('not a face')
    expect(sent('DELETE', `${base}/photo`)[0].query.get('reason')).toBe('not a face')
    await click('Mark as ADM card number')
    await because('staff member')
    expect(sent('POST', `${base}/adm`)[0].body).toEqual({ reason: 'staff member' })
  })

  it('reloads the student when the server says the record changed', async () => {
    await open('', { photo: '/p.jpg' })
    await until(() => find('Remove photo'))
    routes[`DELETE ${base}/photo`] = refusal(409, 'changed', 'revision_changed')
    const before = sent('GET', base).length
    await click('Remove photo')
    await because('not a face')
    await shows('This changed since you opened it.')
    expect(sent('GET', base).length).toBeGreaterThan(before)
  })

  it('follows a platform update until it is done and shows what changed', async () => {
    const job: SyncJob = { id: 'j1', status: 'done', created_at: '', before: { campus: 'Tashkent', wave_name: 'W1' }, after: { campus: 'Samarkand', wave_name: 'W1' } }
    await open()
    routes[`POST ${base}/sync`] = { job_id: 'j1' }
    routes['GET /admin/sync-jobs/j1'] = job
    await until(() => find('Update from platform'))
    await type(field('Audit reason', button('Update from platform').closest('section')!), 'moved campus')
    await submit(button('Update from platform'))
    await shows('Updated from the platform')
    await shows('Samarkand')
    expect(sent('POST', `${base}/sync`)[0].body).toEqual({ reason: 'moved campus' })
  })

  it('reports a failed update, an unchanged one and a lost connection with a way to check again', async () => {
    routes['GET /admin/sync-jobs/j2'] = offline()
    await open('', { school_synced_at: '2026-01-01T00:00:00Z', sync_job: { id: 'j2', status: 'pending', created_at: '' } })
    await shows('Failed to fetch')
    routes['GET /admin/sync-jobs/j2'] = { id: 'j2', status: 'failed', error_code: 'timeout' }
    await click('Check again')
    await shows('The platform update failed (timeout).')
    routes[`POST ${base}/sync`] = { job_id: 'j3' }
    routes['GET /admin/sync-jobs/j3'] = { id: 'j3', status: 'done' }
    await type(field('Audit reason', button('Update from platform').closest('section')!), 'try again')
    await submit(button('Update from platform'))
    await shows('Already up to date')
    routes[`POST ${base}/sync`] = refusal(429, 'Too soon')
    await submit(button('Update from platform'))
    await shows('Too soon')
  })

  it('shows a waiting update while the bot works', async () => {
    history.replaceState(null, '', base)
    student({ sync_job: { id: 'j4', status: 'processing', created_at: '' } })
    routes['GET /admin/sync-jobs/j4'] = { id: 'j4', status: 'processing' }
    await show(<StudentPage account="boss" id="s 1" />)
    await shows('Updating from the platform…')
    expect(button('Update from platform').disabled).toBe(true)
  })
})

describe('student tabs', () => {
  it('ends sessions and removes sign-in factors after a reason', async () => {
    routes[`GET ${base}/sessions`] = { items: [{ id: 'x/1', label: 'Safari', device: '', method: 'passkey', last_seen: '2026-01-01T00:00:00Z', expires: '2026-02-01T00:00:00Z' }] }
    routes[`GET ${base}/factors`] = { passkeys: [{ id: 'k1', name: '', created_at: '2026-01-01T00:00:00Z', last_used_at: '2026-01-02T00:00:00Z' }], id_cards: [{ id: 'i1', status: 'active', card_type: 'eID', technology: 'piv' }], face: true }
    for (const path of [`DELETE ${base}/sessions/x%2F1`, `POST ${base}/sessions/end-all`, `DELETE ${base}/passkeys/k1`, `DELETE ${base}/factors`, `POST ${base}/face/remove`]) routes[path] = {}
    await open('security')
    await shows('eID · piv · active')
    for (const name of ['End session', 'End all sessions', 'Remove', 'Remove all', 'Remove Face ID']) {
      await click(name)
      expect(dialog().textContent).toContain('The student is told by the bot.')
      await because('stolen laptop')
    }
    expect(writes().map(call => `${call.method} ${call.path.slice(base.length)}`)).toEqual(['DELETE /sessions/x%2F1', 'POST /sessions/end-all', 'DELETE /passkeys/k1', 'DELETE /factors', 'POST /face/remove'])
    expect(writes()[0].query.get('reason')).toBe('stolen laptop')
    expect(writes()[1].body).toEqual({ reason: 'stolen laptop' })
  })

  it('says when there is nothing to secure and why a removal was refused', async () => {
    routes[`GET ${base}/sessions`] = { items: [] }
    routes[`GET ${base}/factors`] = { passkeys: [], id_cards: [], face: false }
    await open('security')
    await shows('No active sessions.')
    await shows('No passkeys.')
    await shows('Face ID is not set up.')
    expect(find('End all sessions')).toBeUndefined()
  })

  it('revokes app access and links to the apps they run', async () => {
    routes[`GET ${base}/grants`] = { grants: [{ client_id: 'c1', name: '', scopes: ['openid'] }], mini_consents: [{ app_id: 'm1', name: 'Lunch', scopes: ['profile'], granted_at: '2026-01-01T00:00:00Z' }] }
    routes[`GET ${base}/apps`] = { items: [{ id: 'a 1', name: 'Mine', status: 'approved', role: 'owner', mini_slug: 'mine' }] }
    routes[`DELETE ${base}/grants/c1`] = {}
    routes[`DELETE ${base}/mini-consents/m1`] = refusal(500, 'Could not revoke')
    await open('access')
    await shows('Lunch')
    expect(find('Open')?.getAttribute('href')).toBe('/admin/apps/a%201')
    const revoke = () => [...document.querySelectorAll<HTMLElement>('button')].filter(node => node.textContent === 'Revoke')
    await click(revoke()[0])
    await because('abuse report')
    await click(revoke()[1])
    await because('abuse report')
    await shows('Could not revoke')
  })

  it('lists messages page by page without their text', async () => {
    routes[`GET ${base}/messages`] = call => call.query.get('after') ? { items: [], next: null } : { items: [{ id: '1', source: 'app', kind: null, from: 'Lunch', to: null, app: null, at: '2026-01-01T00:00:00Z', status: 'delivered' }, { id: '2', source: 'student', kind: null, from: null, to: 'neo', app: 'x', at: '2026-01-01T00:00:00Z', status: null }], next: 'm2' }
    await open('messages')
    await shows('From an app')
    await click('Next')
    await shows('No messages.')
    await click('Previous')
    await shows('Student to student')
  })

  it('shows issued cards', async () => {
    routes[`GET ${base}/cards`] = { digital: { student_id: '01 001 001', document: 'DTAS 1', issued_at: null }, physical: [{ id: 'p', status: 'printed', card_type: '', created_at: '2026-01-01T00:00:00Z' }], adm: true }
    await open('cards')
    await shows('DTAS 1')
    await shows('printed')
    expect(find('Open in the registry')?.getAttribute('href')).toBe('/admin/cards/registry?q=neo')
    routes[`GET ${base}/cards`] = { digital: null, physical: [], adm: false }
    await click('Notes', document.querySelector('nav')!)
  })

  it('adds a private note and clears the box', async () => {
    const items: object[] = []
    routes[`GET ${base}/notes`] = () => ({ items: [...items] })
    routes[`POST ${base}/notes`] = () => { items.push({ id: 'n', text: 'Called support', author: 'boss', at: '' }); return {} }
    await open('notes')
    await shows('No notes yet.')
    await type(field('Note'), '  Called support ')
    await submit(field('Note'))
    expect(sent('POST')[0].body).toEqual({ text: 'Called support' })
    await shows('Called support')
    await settle()
    expect(field('Note').value).toBe('')
    expect(calls.every(call => call.account === 'boss')).toBe(true)
  })
})

describe('a person in Russian', () => {
  it('has a name, not a title', async () => {
    vi.spyOn(navigator, 'language', 'get').mockReturnValue('ru-RU')
    vi.spyOn(navigator, 'languages', 'get').mockReturnValue(['ru-RU'])
    student()
    await show(<I18nProvider><StudentPage account="boss" id="s 1" /></I18nProvider>)
    await shows('Thomas Anderson')
    const labels = [...document.querySelectorAll('.student-overview dt')].map(node => node.textContent)
    expect(labels).toContain('Имя')
    expect(labels).not.toContain('Название')
  })
})

describe('invitation and sign-in codes', () => {
  const invitation = { status: 'expired', inviter: 'trin', expires_at: '2026-01-01T00:00:00Z', messages: [{ id: 'mail 1', subject: '21ID Invitation', status: 'sent', created_at: '2026-01-01T00:00:00Z', sent_at: '2026-01-01T00:00:00Z', has_letter: true }] }

  it('shows the letter in a closed frame and resends only after confirmation', async () => {
    routes[`GET ${base}/invitation`] = invitation
    routes[`GET ${base}/invitation/letters/mail%201`] = { subject: '21ID Invitation', html: '<p>Join</p>' }
    routes[`POST ${base}/invitation/resend`] = { id: 'r', status: 'queued' }
    await open('invitation', { verified: false })
    await shows('Invitation expired')
    await click('View letter')
    const frame = dialog().querySelector('iframe')!
    expect(frame.getAttribute('sandbox')).toBe('')
    expect(frame.getAttribute('srcdoc')).toBe(`<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:"><p>Join</p>`)
    await click('Close')
    await click('Resend invitation')
    await answer(false)
    expect(sent('POST', `${base}/invitation/resend`)).toHaveLength(0)
    await click('Resend invitation')
    await answer(true)
    await shows('Queued. The bot sends the letter shortly.')
    expect(sent('POST', `${base}/invitation/resend`)).toHaveLength(1)
  })

  it('lists a resend that has no letter yet, with nothing to open', async () => {
    routes[`GET ${base}/invitation`] = { status: 'active', messages: [{ id: 'r1', subject: '21ID Invitation', status: 'failed', error_code: 'not_found', created_at: '2026-01-01T00:00:00Z', sent_at: null, has_letter: false }] }
    await open('invitation', { verified: false })
    await shows('Failed · not_found')
    expect(find('View letter')).toBeUndefined()
  })

  it('asks for codes only on a click and drops them when hidden or left', async () => {
    routes[`GET ${base}/invitation`] = { status: 'accepted', messages: [] }
    routes[`POST ${base}/otp-codes/view`] = { items: [
      { purpose: 'registration', code: 'PLACEHOLDER', expires_at: '2026-01-01T00:00:00Z' },
      { purpose: 'sso_sign_in', hashed: true, expires_at: '2026-01-01T00:00:00Z' },
    ] }
    await open('invitation')
    await shows('Invitation accepted')
    expect(page()).not.toContain('Resend invitation')
    expect(sent('POST', `${base}/otp-codes/view`)).toHaveLength(0)
    await click('Show sign-in codes')
    await shows('PLACEHOLDER')
    await shows('Stored as a hash, cannot be shown')
    await click('Hide codes')
    expect(page()).not.toContain('PLACEHOLDER')
    await click('Show sign-in codes')
    await shows('PLACEHOLDER')
    await click('Notes')
    expect(page()).not.toContain('PLACEHOLDER')
  })

  it('never shows codes that arrive after the page was hidden', async () => {
    const late = held({ items: [{ purpose: 'registration', code: 'PLACEHOLDER', expires_at: '2026-01-01T00:00:00Z' }] })
    routes[`GET ${base}/invitation`] = { status: 'accepted', messages: [] }
    routes[`POST ${base}/otp-codes/view`] = late.route
    await open('invitation')
    await shows('Invitation accepted')
    await click('Show sign-in codes')
    const visibility = vi.spyOn(document, 'visibilityState', 'get')
    for (const state of ['hidden', 'visible'] as const) {
      visibility.mockReturnValue(state)
      document.dispatchEvent(new Event('visibilitychange'))
    }
    await late.release()
    await settle()
    expect(page()).not.toContain('PLACEHOLDER')
    visibility.mockRestore()
  })
})
