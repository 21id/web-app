// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { Student } from '../../api'
import { click, dialog, field, find, page, refusal, reply, routes, sent, setup, show, shows, submit, type, until, writes } from '../../../test/harness'
import { ConfirmIdentity } from '../../components/confirm-identity'
import { DeleteAccount } from '../../components/delete-account'
import { api } from '../../api'
import { Home } from '../home'
import { Onboarding } from '../onboarding'
import { ProfilePage } from '../profile'
import { SecuritySettings } from '../security'
import { StaffAccounts } from './staff'

setup()

const linked = { id: 's 1', nickname: 'adm_office', account_type: 'adm', name: 'Ada', surname: 'Lane', verified: true, telegram_linked: true, created_at: '2027-01-01T00:00:00Z' }
const invited = { id: 's2', nickname: 'sup_desk', account_type: 'sup', name: 'Sam', surname: '', verified: false, telegram_linked: false, invite_expires_at: '2100-01-08T00:00:00Z' }
const link = 'https://t.me/sample_bot?start=example'
const invite = { invite_url: link, expires_at: '2100-01-08T00:00:00Z' }

const open = async () => {
  history.replaceState(null, '', '/admin/settings/staff')
  routes['GET /admin/staff'] = { items: [linked, invited], next: null }
  await show(<StaffAccounts account="boss" />)
  await shows('adm_office')
}
const because = async (reason: string) => {
  await type(field<HTMLTextAreaElement>('Reason', dialog()), reason)
  await submit(dialog().querySelector('textarea')!)
}

describe('staff accounts', () => {
  it('searches, filters by type and pages', async () => {
    await open()
    expect(page()).toContain('no School 21 data and no admin rights')
    routes['GET /admin/staff'] = call => ({ items: [invited], next: call.query.get('after') ? null : 'c1' })
    await type(field('Search staff accounts'), ' desk ')
    await type(field('Type'), 'sup')
    await submit(field('Search staff accounts'))
    await until(() => !page().includes('adm_office'))
    const query = sent('GET', '/admin/staff').at(-1)!.query
    expect([query.get('q'), query.get('type')]).toEqual(['desk', 'sup'])
    await click('Next')
    expect(sent('GET', '/admin/staff').at(-1)!.query.get('after')).toBe('c1')
    routes['GET /admin/staff'] = { items: [], next: null }
    await click('Previous')
    await shows('No matching staff accounts')
  })

  it('keeps the form when the nickname is taken, then shows the link once', async () => {
    await open()
    await click('New staff account')
    await type(field('Type', dialog()), 'sup')
    await type(field('handle', dialog()), 'Help1')
    await type(field('Given name', dialog()), ' Kim ')
    await type(field('Reason', dialog()), 'Front desk')
    routes['POST /admin/staff'] = refusal(409, 'Taken', 'handle_taken')
    await submit(field('handle', dialog()))
    await shows('This nickname is taken')
    expect(field('handle', dialog()).value).toBe('help1')
    routes['POST /admin/staff'] = () => reply(201, { id: 's3', nickname: 'sup_help1', ...invite })
    await submit(field('handle', dialog()))
    await shows(link)
    expect(sent('POST').at(-1)!.body).toEqual({ account_type: 'sup', handle: 'sup_help1', name: 'Kim', surname: '', reason: 'Front desk' })
    const writeText = vi.fn(async () => undefined)
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
    await click('Copy link')
    expect(writeText).toHaveBeenCalledWith(link)
    await click('Done')
    expect(page()).not.toContain(link)
  })

  it('warns before unlinking a lost Telegram, and only replaces the link of one never linked', async () => {
    await open()
    expect(find('New link: adm_office')).toBeUndefined()
    expect(find('Telegram lost: sup_desk')).toBeUndefined()
    routes['POST /admin/staff/s%201/invite'] = invite
    await click('Telegram lost: adm_office')
    expect(dialog().textContent).toContain('every session of the account ends')
    expect(writes()).toHaveLength(0)
    await because('Lost phone')
    await shows(link)
    expect(sent('POST').at(-1)!.body).toEqual({ reason: 'Lost phone', unlink: true })
    await click('Done')
    routes['POST /admin/staff/s2/invite'] = invite
    await click('New link: sup_desk')
    await because('Link expired')
    expect(sent('POST').at(-1)!.body).toEqual({ reason: 'Link expired', unlink: false })
  })

  it('edits a name and deletes only after the nickname is typed', async () => {
    await open()
    routes['PATCH /admin/staff/s%201'] = { ...linked, name: 'Eve', surname: '' }
    await click('Edit name: adm_office')
    await type(field('Given name', dialog()), 'Eve')
    await type(field('Surname', dialog()), '')
    await because('Wrong name')
    expect(sent('PATCH')[0].body).toEqual({ name: 'Eve', surname: '', reason: 'Wrong name' })

    routes['POST /admin/students/s%201/deletion'] = () => reply(201, { state: 'scheduled', requested_at: '2027-01-01T00:00:00Z', scheduled_for: '2027-01-08T00:00:00Z', nickname: 'adm_office', blockers: [] })
    await click('Delete the account: adm_office')
    await type(field('confirm', dialog()), 'adm_other')
    await because('Left the school')
    expect(sent('POST')).toHaveLength(0)
    await type(field('confirm', dialog()), 'adm_office')
    await because('Left the school')
    expect(sent('POST')[0].body).toEqual({ reason: 'Left the school', confirm: 'adm_office' })
    await shows('Deletion of adm_office is scheduled.')
  })
})

describe('the portal of a staff account', () => {
  const staff = {
    id: 'me', nickname: 'sup_desk', account_type: 'sup', name: 'Sam', surname: null, isic: null, photo_url: '', campus: null, wave: null, phone_number: null,
    public_profile: { enabled: false, url: null }, card: null, communities: [], tribe_logo: null, telegram_linked: true, passkeys: 0, accounts: [], devices: [], apps: [],
  } as unknown as Student
  const common = { save: vi.fn(async () => true), reload: vi.fn(async () => undefined), busy: false, error: '' }

  it('names the account type in the profile and leaves School 21 out', async () => {
    routes['GET /me/contacts'] = { telegram: '', phone: '', other: [], sharing: { telegram: 'nobody', phone: 'nobody', other: 'nobody' } }
    await show(<ProfilePage student={staff} {...common} faceAvailable hardware />)
    await shows('Not set')
    expect(page()).toContain('Support')
    for (const text of ['Verified student', 'Campus', 'Wave', 'Tribe', 'ISIC', 'Public profile', 'Face ID']) expect(page()).not.toContain(text)
    expect(sent('GET', '/school/tribes')).toHaveLength(0)
    await click('Edit')
    expect(dialog().textContent).not.toContain('ISIC')
    await submit(field('Given name', dialog()))
    expect(common.save).toHaveBeenCalledWith('/me', 'PATCH', { name: 'Sam', surname: '', isic: '' })
  })

  it('has no student card at home or in the first steps', async () => {
    routes['GET /me/notices'] = { items: [] }
    routes['GET /me/dashboard'] = { revision: 1, items: [{ id: 'builtin:card', kind: 'builtin', ref: 'card', size: 'wide' }] }
    await show(<Home student={staff} faceAvailable />)
    await until(() => document.querySelector('.home-card'), 'profile tile')
    expect(document.querySelector('.home-card')!.getAttribute('href')).toBe('/profile')
    expect(document.querySelector('a[href="/card"]')).toBeNull()
    await show(<Onboarding student={staff} {...common} done={vi.fn()} />)
    expect(document.querySelector('.welcome-card')).toBeNull()
    await click('Skip setup')
    expect(writes()).toHaveLength(0)
  })

  it('never offers a code by email', async () => {
    await show(<SecuritySettings student={staff} {...common} />)
    expect(page()).not.toContain('student.21-school.ru')

    routes['GET /me/deletion'] = { state: 'none', nickname: 'sup_desk', blockers: [] }
    await show(<DeleteAccount account="me" changed={vi.fn()} close={vi.fn()} />)
    await until(() => find('Delete in 7 days'))
    expect(find('Delete now')).toBeUndefined()

    routes['GET /me/reauth'] = { methods: ['email'], valid_until: null }
    routes['POST /telegram-link'] = refusal(428, 'Confirm', 'recent_sign_in_required')
    await show(<ConfirmIdentity student={staff} />)
    api('/telegram-link', 'POST', undefined, 'me').catch(() => undefined)
    await shows('This account has no school email')
    expect(find('Code by school email')).toBeUndefined()
    expect(find('Send code')).toBeUndefined()
  })
})
