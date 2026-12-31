// @vitest-environment jsdom
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { answer, button, click, dialog, field, find, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until } from '../../test/harness'
import { StartDeletion, Deletions } from './admin/deletions'
import type { Student } from '../api'
import type { Deletion } from '../api-deletion'
import { PhysicalCard } from './card-order'
import { DeletionScreen } from './deletion-screen'
import { ProfilePage } from './profile'
import { PrivacySettings } from './privacy-settings'
import { TelegramSignIn } from './telegram-signin'

setup()

const none = { state: 'none', nickname: 'neo', blockers: [] }
const scheduled = { state: 'scheduled' as const, nickname: 'neo', scheduled_for: '2027-01-05T10:00:00Z' }
const later = () => new Date(Date.now() + 300_000).toISOString()

describe('Telegram sign-in', () => {
  const started = () => ({ id: 'a'.repeat(32), url: 'https://t.me/bot?start=si_x', number: '42', expires_at: later() })
  const signedIn = vi.fn()
  const view = (complete = vi.fn(async () => undefined)) => <TelegramSignIn challenge="c h" complete={complete} signedIn={signedIn} />

  it('shows the number and link, then asks for the code without a tap', async () => {
    let state = 'waiting'
    routes['POST /telegram-signin/start'] = started()
    routes['POST /telegram-signin/status'] = () => ({ state, nickname: 'neo', telegram_username: 'neo_tg', asked: false })
    routes['POST /telegram-signin/email'] = { id: 'e1' }
    await show(view())
    await shows('Waiting for Telegram…')
    expect(find('Open Telegram')?.getAttribute('href')).toBe('https://t.me/bot?start=si_x')
    expect(page()).toContain('press the number 42')
    state = 'confirmed'
    window.dispatchEvent(new Event('focus'))
    await until(() => sent('POST', '/telegram-signin/email').length === 1, 'sends the code')
  })

  it.each([['refused', 'refused in Telegram'], ['blocked', 'cannot write to you'], ['expired', 'has expired']])('offers a new start and email when %s', async (state, text) => {
    routes['POST /telegram-signin/start'] = started()
    routes['POST /telegram-signin/status'] = { state }
    await show(view())
    await shows(text)
    expect(find('Use school email instead')?.getAttribute('href')).toBe('/signin?challenge=c%20h&method=email')
    await click('Start again')
    await until(() => sent('POST', '/telegram-signin/start').length === 2, 'starts again')
  })

  const confirmed = async (extra: object, verified: object, complete = vi.fn(async () => undefined)) => {
    routes['POST /telegram-signin/start'] = started()
    routes['POST /telegram-signin/status'] = { state: 'confirmed', nickname: 'neo', telegram_username: null, asked: false, ...extra }
    routes['POST /telegram-signin/email'] = { id: 'e1' }
    routes['POST /email/verify'] = { status: 'ready', ...verified }
    await show(view(complete))
    return complete
  }
  const enter = async () => {
    await type(field('Verification code'), '123456')
    await submit(field('Verification code'))
  }

  it('asks before sending a code for a typed nickname, then offers to connect', async () => {
    const complete = await confirmed({ asked: true }, { telegram: 'offer', telegram_username: 'neo_tg' })
    await shows('Is this you?')
    expect(page()).toContain('has no username')
    expect(sent('POST', '/telegram-signin/email')).toHaveLength(0)
    await click('Yes, send the code')
    await enter()
    await shows('Connect Telegram @neo_tg')
    expect(complete).not.toHaveBeenCalled()
    routes['POST /telegram-signin/connect'] = { telegram: 'linked' }
    await click('Connect')
    expect(complete).toHaveBeenCalledOnce()
  })

  it.each([
    ['not_linked', 'Telegram was not connected'],
    ['other_linked', 'another Telegram account'],
  ])('says why Telegram stayed as it was (%s)', async (telegram, text) => {
    const complete = await confirmed({}, { telegram })
    await enter()
    await shows(text)
    expect(signedIn).toHaveBeenCalled()
    await click('Continue')
    expect(complete).toHaveBeenCalledOnce()
    expect(sent('POST', '/telegram-signin/email')).toHaveLength(1)
  })

  it('continues without connecting, or says the offer ran out', async () => {
    const complete = await confirmed({}, { telegram: 'offer', telegram_username: null })
    await enter()
    await shows('It has no username')
    routes['POST /telegram-signin/connect'] = refusal(410, 'x', 'telegram_offer_expired')
    await click('Connect')
    await shows('This offer has expired')
    await click('Continue')
    expect(complete).toHaveBeenCalledOnce()
  })

  it('gets a new link when somebody else opened this one', async () => {
    routes['POST /telegram-signin/start'] = started()
    routes['POST /telegram-signin/status'] = { state: 'taken' }
    await show(view())
    await shows('Somebody else opened this link.')
    await click('Get a new link')
    await until(() => sent('POST', '/telegram-signin/start').length === 2, 'new link')
  })

  it.each([
    [refusal(429, 'x', 'rate_limited', { retry_after: 30 }), 'Please wait 30 seconds'],
    [refusal(410, 'x', 'login_request_expired'), 'Start again from the app'],
    [offline(), 'Failed to fetch'],
  ])('explains why it could not start', async (route, text) => {
    routes['POST /telegram-signin/start'] = route
    await show(view())
    await shows(text)
    expect(find('Use school email instead')).toBeTruthy()
  })
})

describe('data and account', () => {
  const open = async (changed = vi.fn()) => {
    routes['GET /me/app-handovers'] = { items: [{ id: 'app1', name: 'Lunch', owner: 'trin' }] }
    await show(<PrivacySettings account="me" changed={changed} />)
    return changed
  }

  it('builds the export and accepts an offered app', async () => {
    routes['POST /me/export'] = { url: 'https://files/x.zip', filename: 'x.zip', size: 1, expires_at: later() }
    routes['POST /me/app-handovers/app1/accept'] = () => new Response(null, { status: 204 })
    await open()
    await click('Download my data')
    await shows('The link works for 10 minutes.')
    expect(find('Download ZIP')?.getAttribute('href')).toBe('https://files/x.zip')
    await click('Accept')
    await answer(true)
    await shows('API keys were revoked')
  })

  it('lists what blocks deletion with a way out of each', async () => {
    routes['GET /me/deletion'] = { ...none, blockers: [
      { code: 'card_order_open', names: [], items: [] },
      { code: 'global_admin', names: [], items: [] },
      { code: 'community_owner', names: ['Chess'], items: [{ id: 'c1', name: 'Chess' }] },
      { code: 'app_published', names: ['Lunch'], items: [{ id: 'app1', name: 'Lunch', hosted: true, managers: ['trin'], offered_to: 'trin' }] },
    ] }
    for (const path of ['deletion/communities/c1/release', 'deletion/apps/app1/handover', 'deletion/apps/app1/withdraw']) routes[`POST /me/${path}`] = () => new Response(null, { status: 204 })
    await open()
    await click('Delete my account')
    await shows('Finish the steps below')
    expect(find('Open card orders')?.getAttribute('href')).toBe('/physical')
    await click('Give up ownership')
    await click('Confirm', [...document.querySelectorAll('dialog')].at(-1)!)
    await click('Offer the app')
    await click('Withdraw app')
    await type(field('Type the app name'), 'lunch')
    await submit(field('Type the app name'))
    expect(sent('POST', '/me/deletion/apps/app1/withdraw')[0].body).toEqual({ confirm: 'lunch' })
    expect(sent('POST', '/me/deletion/apps/app1/handover')[0].body).toEqual({ manager: 'trin' })
  })

  it('needs the nickname typed before it deletes', async () => {
    routes['GET /me/deletion'] = none
    routes['POST /me/deletion'] = { ...scheduled, blockers: [] }
    const changed = await open()
    await click('Delete my account')
    await shows('Type your nickname neo')
    expect((button('Delete in 7 days', dialog()) as HTMLButtonElement).disabled).toBe(true)
    await type(field('Type your nickname'), 'NEO')
    await submit(field('Type your nickname'))
    expect(sent('POST', '/me/deletion')[0].body).toEqual({ confirm: 'NEO', immediately: false })
    expect(changed).toHaveBeenCalled()
    await until(() => !document.querySelector('dialog'), 'closes the form once the request is made')
    await click('Delete my account')
    await shows('Type your nickname neo')
    await type(field('Type your nickname'), 'neo')
    await click('Delete now')
    routes['POST /me/deletion/code'] = { id: 'c1' }
    await answer(true)
    await shows('Enter the code sent to')
    await type(field('Verification code'), '123456')
    await submit(field('Verification code'))
    expect(sent('POST', '/me/deletion')[1].body).toEqual({ confirm: 'neo', immediately: true, code_id: 'c1', code: '123456' })
  })

  it('keeps an account whose deletion is scheduled', async () => {
    routes['GET /me/app-handovers'] = { items: [] }
    routes['DELETE /me/deletion'] = () => new Response(null, { status: 204 })
    const changed = vi.fn()
    await show(<PrivacySettings account="me" deletion={scheduled} changed={changed} />)
    await click('Keep my account')
    expect(changed).toHaveBeenCalledWith(expect.objectContaining({ state: 'none' }))
  })

  it('reloads the connected apps once a deletion is scheduled or cancelled', async () => {
    routes['GET /me/app-handovers'] = { items: [] }
    routes['GET /auth/scopes'] = []
    routes['GET /me/blocks'] = { items: [] }
    routes['GET /me'] = refusal(500, 'First load')
    routes['DELETE /me/deletion'] = () => new Response(null, { status: 204 })
    function Page() {
      const [deletion, setDeletion] = useState<Deletion>({ state: 'none', nickname: 'neo' })
      return <><button onClick={() => setDeletion(scheduled)}>schedule</button><PrivacySettings account="me" deletion={deletion} changed={setDeletion} /></>
    }
    await show(<Page />)
    await shows('First load')
    routes['GET /me'] = refusal(500, 'After scheduling')
    await click('schedule')
    await shows('After scheduling')
    routes['GET /me'] = refusal(500, 'After cancelling')
    await click('Keep my account')
    await shows('After cancelling')
  })

  it('shows the waiting period first, then says it was cancelled', async () => {
    routes['DELETE /me/deletion'] = refusal(409, 'x', 'deletion_in_progress')
    const cancelled = vi.fn()
    await show(<DeletionScreen account="me" deletion={scheduled} cancelled={cancelled} keepGoing={vi.fn()} signOut={vi.fn()} />)
    await click('Keep my account')
    await shows('can no longer be cancelled')
    routes['DELETE /me/deletion'] = () => new Response(null, { status: 204 })
    await click('Keep my account')
    await shows('Set up Face ID')
    await click('Continue')
    expect(cancelled).toHaveBeenCalledOnce()
  })
})

describe('getting there and back', () => {
  it('says a running deletion needs nothing more from the student', async () => {
    await show(<DeletionScreen account="me" deletion={{ state: 'running', nickname: 'neo' }} cancelled={vi.fn()} signOut={vi.fn()} />)
    expect(page()).toContain('You can close this page')
    expect(find('Keep my account')).toBeUndefined()
  })

  it('offers a way out when card orders cannot be loaded', async () => {
    routes['GET /issuance/orders'] = refusal(500, 'Broken order')
    routes['GET /physical'] = { rows: [] }
    routes['GET /issuance/series'] = []
    await show(<PhysicalCard student={{ id: 'me', nickname: 'neo' } as Student} />)
    await shows('Broken order')
    expect(find('Back to 21ID')?.getAttribute('href')).toBe('/')
    expect(find('Try again')).toBeTruthy()
  })

  it('reaches data and account from the profile', async () => {
    const student = { id: 'me', nickname: 'neo', name: '', surname: '', photo_url: '', devices: [], accounts: [], communities: [], public_profile: { enabled: false, url: null } } as unknown as Student
    await show(<ProfilePage student={student} save={vi.fn(async () => true)} reload={vi.fn(async () => undefined)} busy={false} error="" />)
    expect([...document.querySelectorAll('a')].find(link => link.textContent?.includes('Data and account'))?.getAttribute('href')).toBe('/settings/apps#data')
  })
})

describe('administrators', () => {
  const job = { student_id: 's1', nickname: 'neo', source: 'student', requested_at: '2027-01-01T00:00:00Z', scheduled_for: '2027-01-08T00:00:00Z', completed_at: null, attempts: 2, error_code: 'storage', waiting_for_bot: true, stuck: true }

  it('cancels and retries requests with a reason', async () => {
    routes['GET /admin/deletions'] = { items: [{ ...job, id: 'j1', state: 'scheduled' }] }
    routes['DELETE /admin/students/s1/deletion'] = () => new Response(null, { status: 204 })
    routes['POST /admin/deletions/j1/retry'] = () => new Response(null, { status: 204 })
    await show(<Deletions account="me" />)
    for (const name of ['Cancel request', 'Retry']) {
      await shows('Waiting for the bot.')
      await click(name)
      await type(field('Reason'), 'asked by mail')
      await submit(field('Reason'))
    }
    expect(sent('DELETE', '/admin/students/s1/deletion')[0].body).toEqual({ reason: 'asked by mail' })
    expect(sent('POST', '/admin/deletions/j1/retry')).toHaveLength(1)
  })

  it('starts a deletion only with the right nickname', async () => {
    routes['POST /admin/students/s1/deletion'] = () => new Response(JSON.stringify({ ...scheduled, blockers: [] }), { status: 201 })
    await show(<StartDeletion account="me" id="s1" nickname="neo" />)
    await click('Start deletion (request received another way)')
    await type(field('Reason'), 'asked by mail')
    await type(field('Type the nickname'), 'neo')
    await submit(field('Reason'))
    expect(sent('POST', '/admin/students/s1/deletion')[0].body).toEqual({ reason: 'asked by mail', confirm: 'neo' })
  })
})
