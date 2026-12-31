// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import type { Save } from '../api'
import type { DeveloperApp } from '../api-platform'
import { button, click, dialog, field, find, fire, offline, page, refusal, routes, sent, setup, show, shows, submit, type, until, writes } from '../../test/harness'
import { choose } from '../../test/media'
import { AppNotificationSettings } from './app-notification-settings'
import { Applications } from './apps'
import { AppActions } from './developer-actions'
import { ApiKeys, ClientSecrets } from './developer-keys'
import { ApplicationForm } from './developer-form'
import { CopyButton } from './developer-ui'

setup()

const id = '11111111-1111-4111-8111-111111111111'
const app = {
  id, name: 'Lunch', description: 'Food', url: 'https://lunch.example', domain: 'lunch.example', redirect_uri: 'https://lunch.example/cb', redirect_uris: ['https://lunch.example/cb', 'https://two.example/cb'],
  scopes: ['openid', 'profile'], hosting: true, subdomain: '', status: 'approved', client_id: 'cid', test_client_id: 'tcid', login_url: 'https://lunch.example/in',
  privacy_url: 'https://lunch.example/p', tos_url: 'https://lunch.example/t', client_type: 'public', device_flow: true, testers: [{ nickname: 'neo', status: 'accepted' }], icon_url: '/icon.png',
} as DeveloperApp
const limits = { limits: { per_sender: 1, per_app: 10, per_recipient: 2 }, used_today: 3 }
const words = { en: 'Book', ru: 'Бронь', uz: 'Band', uz_new: 'Band', tg: 'Брон' }

function clipboard(writeText = vi.fn(async () => undefined)) {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
  return writeText
}
function detail() {
  routes[`GET /apps/${id}/actions`] = { slug: 'lunch', items: [] }
  routes[`GET /apps/${id}/keys`] = { items: [] }
  routes[`GET /apps/${id}/notification-templates`] = []
  routes[`GET /apps/${id}/message-limits`] = limits
}
/** The page of one app, saving through the given function. */
async function overview(save: Save, overrides: Partial<DeveloperApp> = {}, path = `/apps/${id}`) {
  detail()
  await show(<Applications apps={[{ ...app, ...overrides }]} path={path} account="a1" save={save} busy={false} error="" />)
}
const saved = () => vi.fn<Save>(async () => true)

describe('the developer console', () => {
  it('searches and filters the registered apps', async () => {
    const other = { ...app, id: '2', name: 'Chess', status: 'rejected', domain: 'chess.example', mini: { source: 'hosted', slug: 'chess', status: 'approved', hidden: true } } as DeveloperApp
    await show(<Applications apps={[app, other]} path="/apps" account="a1" save={saved()} busy={false} error="" />)
    await shows('chess · Mini-app: Hidden')
    await type(field('Search apps'), 'lunch')
    expect(page()).not.toContain('Chess')
    await type(field('Search apps'), '')
    await type(field('Status'), 'rejected')
    expect(page()).not.toContain('lunch.example')
    await type(field('Search apps'), 'zzz')
    await shows('No apps match your search')
    await show(<Applications apps={[]} path="/apps" account="a1" save={saved()} busy={false} error="" />)
    await shows('No registered apps yet')
  })

  it('uploads an icon, invites a tester and mints a test token that can be copied', async () => {
    const save = saved()
    const writeText = clipboard()
    routes[`POST /apps/${id}/test-token`] = { token: 'tok-123', expires_at: '2027-01-01T10:00:00Z' }
    await overview(save)
    await shows('21ID adds the addresses of the hosted mini-app')
    const input = document.querySelector<HTMLInputElement>('input[type=file]')!
    await fire(input, choose(input, new File(['x'], 'a.gif', { type: 'image/gif' })))
    await shows('Choose a JPEG, PNG or WebP image')
    expect(save).not.toHaveBeenCalled()
    await fire(input, choose(input, new File(['x'], 'a.png', { type: 'image/png' })))
    expect(save.mock.calls[0].slice(0, 2)).toEqual([`/apps/${id}/icon`, 'POST'])
    expect(document.querySelector('.app-icon img')?.getAttribute('src')).toMatch(/icon\.png\?v=\d+/)

    await type(field('School 21 nickname'), 'trin')
    await submit(field('School 21 nickname'))
    expect(save).toHaveBeenLastCalledWith(`/apps/${id}/testers`, 'POST', { nickname: 'trin' })
    await shows('Invitation sent to trin.')

    await click('Generate test token')
    await shows('tok-123')
    expect(sent('POST')[0].account).toBe('a1')
    await click('Copy token')
    expect(writeText).toHaveBeenCalledWith('tok-123')
    await shows('Copied')
    clipboard(vi.fn(async () => { throw new Error('denied') }))
    await click('Copied')
    await shows('Select the token to copy it manually.')
    routes[`POST /apps/${id}/test-token`] = refusal(429, 'Too many tokens')
    await click('Replace test token')
    await shows('Too many tokens')
    expect(page()).not.toContain('tok-123')
  })

  it('mints the first token for a new app and drops the marker from the address', async () => {
    history.replaceState(null, '', `/apps/${id}#created`)
    routes[`POST /apps/${id}/test-token`] = { token: 'first', expires_at: '2027-01-01T10:00:00Z' }
    await overview(saved(), { status: 'pending', testers: [] })
    await shows('first')
    expect(location.hash).toBe('')
    await shows('No testers yet.')
    expect(find('Edit request')?.getAttribute('href')).toBe(`/apps/${id}/edit`)
  })

  it.each([
    ['rejected', 'This app was rejected: Spam'],
    ['suspended', 'This app is suspended: Spam'],
  ])('explains a %s app', async (status, message) => {
    await overview(saved(), { status, review_reason: 'Spam' })
    await shows(message)
  })

  it('opens the public card of an app this account does not manage and switches account', async () => {
    const save = saved()
    routes[`GET /apps/${id}/overview`] = { name: 'Theirs', domain: 'x.example', description: 'd', accounts: [{ id: 'other', nickname: 'boss' }] }
    await show(<Applications apps={[]} path={`/apps/${id}`} account="a1" save={save} busy={false} error="" />)
    await shows('Theirs')
    await click('Switch to boss')
    expect(save).toHaveBeenCalledWith('/accounts/other/main', 'POST', {})
    await show(<Applications apps={[]} path="/apps/22222222-2222-4222-8222-222222222222" account="a1" save={save} busy={false} error="" />)
    await shows('Application unavailable')
  })
})

describe('app actions', () => {
  it('validates, creates with every language, edits and submits', async () => {
    const action = { id: 'x/1', name: 'book', titles: words, descriptions: words, sensitive: false, status: 'draft', review_reason: null }
    let items: object[] = []
    routes[`GET /apps/${id}/actions`] = () => ({ slug: items.length ? 'rooms' : null, items })
    routes[`POST /apps/${id}/actions`] = refusal(409, 'exists', 'action_exists')
    routes[`PATCH /apps/${id}/actions/x%2F1`] = {}
    await show(<AppActions appId={id} account="a1" />)
    await shows('No actions yet')
    await click('New action')
    await click('Save action')
    await submit(button('Save action'))
    await shows('for the app short name.')
    await type(field('App short name'), 'rooms')
    await type(field('Action code'), 'book')
    for (const node of document.querySelectorAll('input[lang], textarea[lang]')) await type(node, 'Book it')
    await click(field('Sensitive'))
    await submit(button('Save action'))
    await shows('This action code is already used.')
    expect(sent('POST')[0].body).toMatchObject({ slug: 'rooms', name: 'book', sensitive: true, titles: { tg: 'Book it' } })
    await click('Cancel')
    items = [action]
    await show(<AppActions key="2" appId={id} account="a1" />)
    await until(() => find('Edit'))
    await click('Edit')
    await submit(button('Save action'))
    expect(sent('PATCH')[0].body).toEqual({ titles: words, descriptions: words, sensitive: false })
    await until(() => find('Submit for review'))
    await click('Submit for review')
    expect(sent('PATCH')[1].body).toEqual({ submit: true })
  })
})

describe('keys and secrets', () => {
  it('creates a key of the chosen kind and revokes only after confirmation', async () => {
    const key = { id: 'k/1', prefix: 'sk_abc', mode: 'live', created_at: '2026-01-01T00:00:00Z', last_used_at: '2026-01-02T00:00:00Z', revoked_at: null }
    routes[`GET /apps/${id}/keys`] = { items: [key, { ...key, id: 'k2', prefix: 'sk_old', mode: 'test', last_used_at: null, revoked_at: 'x' }] }
    routes[`POST /apps/${id}/keys`] = { ...key, key: 'sk_full' }
    routes[`DELETE /apps/${id}/keys/k%2F1`] = {}
    await show(<ApiKeys appId={id} account="a1" />)
    await shows('Never used')
    await click(field('Live'))
    await click('Create key')
    await shows('sk_full')
    expect(sent('POST')[0].body).toEqual({ mode: 'live' })
    expect(button('Create key').disabled).toBe(true)
    await click('I saved it')
    expect(page()).not.toContain('sk_full')
    await click('Revoke')
    await click('Cancel', dialog())
    expect(sent('DELETE')).toHaveLength(0)
    await click('Revoke')
    await click('Revoke', dialog())
    await shows('Key sk_abc… revoked.')
    routes[`DELETE /apps/${id}/keys/k%2F1`] = offline()
    await click('Revoke')
    await click('Revoke', dialog())
    await shows('Failed to fetch')
  })

  it('asks before replacing a secret and shows it once', async () => {
    routes[`POST /apps/${id}/secret`] = { client_id: 'cid', client_secret: 'shh' }
    await show(<ClientSecrets app={{ ...app, secret_rotation_required: true }} account="a1" />)
    await shows('Students cannot sign in yet.')
    await click('New sandbox secret')
    await click('Cancel', dialog())
    expect(writes()).toHaveLength(0)
    await click('New live secret')
    expect(dialog().textContent).toContain('It is shown once.')
    await click('Create secret', dialog())
    await shows('shh')
    expect(sent('POST')[0].body).toEqual({ environment: 'production' })
    expect(page()).not.toContain('Students cannot sign in yet.')
    await click('I saved it')
    expect(page()).not.toContain('shh')
  })

  it('says when copying is not allowed', async () => {
    const writeText = clipboard()
    await show(<CopyButton value="abc" label="Copy it" />)
    await click('Copy it')
    await shows('Copied to clipboard.')
    writeText.mockRejectedValue(new Error('no'))
    await click('Copy it')
    await shows('Select the text to copy it manually.')
  })
})

describe('notification templates', () => {
  it('types every placeholder, previews it and submits', async () => {
    const template = { id: 't1', app_id: id, app_name: 'Study', text: 'Old', fields: {}, status: 'rejected', review_reason: 'Too vague', reviewed_at: '2026-01-02T00:00:00Z', revision: 'v1' }
    routes[`GET /apps/${id}/notification-templates`] = [template]
    routes[`GET /apps/${id}/message-limits`] = limits
    routes[`POST /apps/${id}/notification-templates`] = { ...template, id: 't2', text: 'New', status: 'pending' }
    await show(<AppNotificationSettings appId={id} account="a1" />)
    await shows('3 of 10')
    await shows('Rejected: Too vague')
    await shows('Next: fix what the reason says and send it again.')
    await click('Correct and send again')
    expect(field<HTMLTextAreaElement>('Message template').value).toBe('Old')
    await type(field('Message template'), 'Hi {{name}}, {{n}} at {{when}} {bad')
    await shows('Use only literal')
    expect(button('Submit for approval').disabled).toBe(true)
    await type(field('Message template'), 'Hi {{name}}, {{n}} {{ok}}')
    const set = (name: string) => [...document.querySelectorAll('fieldset')].find(node => node.querySelector('legend')?.textContent === name)!
    await type(field('Maximum characters', set('name')), '20')
    await type(field('Preview value', set('name')), 'Neo')
    await type(field('Value type', set('n')), 'integer')
    await type(field('Minimum', set('n')), '1')
    await type(field('Maximum', set('n')), '9')
    await type(field('Value type', set('ok')), 'boolean')
    await shows('Hi Neo, [n] false')
    await type(field('Preview value', set('ok')), 'true')
    await submit(button('Submit for approval'))
    expect(sent('POST')[0].body).toEqual({ replaces: 't1', text: 'Hi {{name}}, {{n}} {{ok}}', fields: {
      name: { type: 'string', max_length: 20, minimum: -1000000, maximum: 1000000 },
      n: { type: 'integer', max_length: 200, minimum: 1, maximum: 9 },
      ok: { type: 'boolean', max_length: 200, minimum: -1000000, maximum: 1000000 },
    } })
    await shows('t2')
    routes[`GET /apps/${id}/notification-templates`] = [{ ...template, status: 'approved' }]
    await click('Refresh status')
    await shows('Approved')
    routes[`GET /apps/${id}/notification-templates`] = refusal(500, 'Cannot load templates')
    await click('Refresh status')
    await shows('Cannot load templates')
  })
})

const scope = (scopeId: string, extra: object = {}) => ({ id: scopeId, titles: { en: scopeId }, descriptions: { en: '' }, sensitive: false, locked: false, provider: null, ...extra })

describe('the request form', () => {
  it('walks through every step of an own-server app, then puts a refused field back in view', async () => {
    history.replaceState(null, '', '/apps/new')
    routes['GET /auth/scopes'] = [scope('openid', { locked: true }), scope('profile'), scope('phone', { sensitive: true })]
    routes['POST /apps'] = refusal(409, 'An address of the app is required.', 'app_address_required')
    await show(<ApplicationForm account="a1" save={saved()} busy={false} error="" />)
    await until(() => find('Continue'), 'form')
    const next = () => submit(button('Continue'))
    await next()
    await shows('Enter a name.')
    await type(field('App name'), 'Lunch')
    await type(field('Description'), 'Food')
    await click(field('Request hosting'))
    await type(field('Requested subdomain'), 'Bad_')
    await next()
    await shows('Use a single subdomain label')
    await type(field('Requested subdomain'), 'lunch')
    await click(field('This app has its own server'))
    await click(field('Sign in on devices without a browser'))
    await next()
    await type(field('Website URL'), 'https://lunch.example')
    await type(field('Domain'), 'lunch.example')
    await type(field('Callback URL'), 'https://other.example/cb')
    await next()
    await shows('Use an HTTPS callback on your registered domain')
    await type(field('Callback URL'), 'https://lunch.example/cb')
    await type(field('Privacy policy URL'), 'https://lunch.example/p')
    await type(field('Terms of use URL'), 'https://lunch.example/t')
    await next()
    await click(document.querySelectorAll<HTMLElement>('.scope-item input')[2])
    await next()
    await shows('Explain why you need each permission.')
    await type(field('Why do you need'), 'calls')
    await next()
    await shows('Server app')
    await click('Back')
    await until(() => find('Continue'))
    await next()
    await submit(button('Submit for review'))
    expect(sent('POST')[0].body).toMatchObject({ name: 'Lunch', hosting: true, subdomain: 'lunch', client_type: 'confidential', device_flow: true, scopes: ['openid', 'profile', 'phone'], scope_reasons: { phone: 'calls' } })
    await shows('Enter the website, domain and callback URL, or let 21ID host the mini-app.')
    expect(location.search).toBe('?step=addresses')
  })

  it('saves an edited request and keeps the form when the server refuses', async () => {
    history.replaceState(null, '', `/apps/${id}/edit?step=review`)
    routes['GET /auth/scopes'] = [scope('openid'), scope('profile')]
    const save = vi.fn<Save>(async () => false)
    await show(<ApplicationForm app={{ ...app, status: 'pending' }} account="a1" save={save} busy={false} error="Not saved" />)
    await until(() => find('Save changes'), 'review')
    await submit(button('Save changes'))
    expect(save.mock.calls[0].slice(0, 2)).toEqual([`/apps/${id}`, 'PUT'])
    expect(button('Save changes').disabled).toBe(false)
    await shows('Not saved')
  })

  it('offers to retry when permissions cannot load and to drop a permission that is gone', async () => {
    history.replaceState(null, '', `/apps/${id}/edit?step=permissions`)
    routes['GET /auth/scopes'] = refusal(500, 'x')
    const stale = { ...app, status: 'pending', scopes: ['openid', 'gone'] }
    await show(<ApplicationForm app={stale} account="a1" save={saved()} busy={false} error="" />)
    await shows('Cannot load the permission list.')
    routes['GET /auth/scopes'] = [scope('openid')]
    await click('Try again')
    await shows('is no longer available.')
    await click('Remove')
    expect(page()).not.toContain('is no longer available.')
  })
})
