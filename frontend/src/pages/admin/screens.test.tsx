// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { button, click, dialog, field, find, page, refusal, routes, sent, setup, show, shows, submit, type, writes } from '../../../test/harness'
import { AppFiles, FilesTotal, OwnFiles } from './app-files'
import { Hosting } from '../../mini/hosting'
import { Management } from '../management'
import { DeviceReview } from './device-review'
import { Terminals } from './terminals'
import { TerminalLogin } from '../terminal-login'

setup()

const MB = 1024 * 1024
const limits = { total_bytes: 200 * MB, file_bytes: 100 * MB, download_bytes: 5120 * MB, files: 10000 }
const usage = { enabled: true, bytes: 512, files: 1, downloaded_bytes: 2048 * MB, month: '2027-01', limits }

describe('files of an app', () => {
  it('saves the limits in bytes and reloads', async () => {
    routes['GET /admin/apps/a1/files'] = { ...usage, hosted: true }
    routes['PUT /admin/apps/a1/files'] = usage
    await show(<AppFiles id="a1" account="boss" />)
    expect(page()).toContain('2.00 GB of 5.00 GB')
    await type('Total storage, MB', '1.5')
    await click(field<HTMLInputElement>('This app may keep files'))
    await submit(field('Number of files'))
    expect(sent('PUT')[0].body).toEqual({ enabled: false, limits: { ...limits, total_bytes: 1.5 * MB } })
    expect(sent('GET')).toHaveLength(2)
  })

  it('keeps what was typed when saving is refused', async () => {
    routes['GET /admin/apps/a1/files'] = { ...usage, enabled: false, hosted: true, limits: { ...limits, files: 0 } }
    routes['PUT /admin/apps/a1/files'] = refusal(422, 'Check limits')
    await show(<AppFiles id="a1" account="boss" />)
    await type('One file, MB', '7')
    await submit(field('Number of files'))
    await shows('Check limits')
    expect(field('One file, MB').value).toBe('7')
    expect(sent('GET')).toHaveLength(1)
  })

  it('offers no limits to an app that is not hosted', async () => {
    routes['GET /admin/apps/a1/files'] = { ...usage, hosted: false }
    await show(<AppFiles id="a1" account="boss" />)
    expect(page()).toContain('Only apps hosted by 21ID can keep files.')
    expect(find('Save')).toBeUndefined()
  })

  it('shows the developer numbers, or how to turn files on', async () => {
    routes['GET /apps/a1/files'] = usage
    routes['GET /apps/a2/files'] = { ...usage, enabled: false }
    await show(<><OwnFiles id="a1" account="me" /><OwnFiles id="a2" account="me" /></>)
    expect(page()).toContain('1 KB of 200.0 MB')
    expect(page()).toContain('Ask a 21ID administrator')
  })

  it('totals every app and says when none keeps files', async () => {
    const row = { app_id: 'a1', name: 'Music', enabled: true, bytes: 3 * MB, files: 2, downloaded_bytes: 0, total_bytes: 200 * MB }
    routes['GET /admin/files'] = { bytes: 3 * MB, files: 2, downloaded_bytes: 0, month: '2027-01', items: [row, { ...row, app_id: 'gone', name: null, enabled: false }] }
    await show(<FilesTotal account="boss" />)
    expect(find('Music')?.getAttribute('href')).toBe('/admin/apps/a1?tab=files')
    expect(find('gone')).toBeTruthy()
    expect(page()).toContain('off')
    routes['GET /admin/files'] = { bytes: 0, files: 0, downloaded_bytes: 0, month: '2027-01', items: [] }
    await show(<FilesTotal key="empty" account="other" />)
    await shows('No app keeps files yet.')
  })
})

const release = { number: 2, entry: '/api/screen', kinds: ['panel-480'], public: false, config: {}, note: 'New menu', status: 'pending', reason: null, submitted_at: '2026-12-01T10:00:00Z' }

describe('review of a screen release', () => {
  it('approves, and rejects only with a reason', async () => {
    routes['GET /apps/a1/device'] = { releases: [release], assigned: [], history: [] }
    routes['POST /admin/device-releases/a1/2/decision'] = {}
    let done = 0
    await show(<DeviceReview account="boss" app="a1" admin done={() => { done += 1 }} />)
    expect(button('Reject').disabled).toBe(true)
    await click('Approve')
    await type('Reason', ' Too slow ')
    await click('Reject')
    expect(sent('POST').map(call => call.body)).toEqual([{ decision: 'approve', reason: '' }, { decision: 'reject', reason: 'Too slow' }])
    expect(done).toBe(2)
  })

  it('shows decided releases, where they run and what happened, without decisions', async () => {
    routes['GET /apps/a1/device'] = {
      releases: [{ ...release, status: 'rejected', reason: 'Unreadable', note: '', public: true }, { ...release, number: 1, status: 'unknown-state' }],
      assigned: [{ terminal_id: null, name: 'Tashkent', release: 1, config: {} }],
      history: [{ action: 'device.assign', at: '2026-12-02T10:00:00Z', release: 1 }, { action: 'device.other', at: '2026-12-02T11:00:00Z' }],
    }
    await show(<DeviceReview account="me" app="a1" admin={false} done={() => {}} />)
    for (const text of ['Unreadable', 'Opens without sign-in', 'unknown-state', 'Tashkent · #1', 'Assigned to a screen #1', 'device.other']) expect(page()).toContain(text)
    expect(find('Approve')).toBeUndefined()
  })

  it('says nothing to an owner and a sentence to an administrator when there is no release', async () => {
    routes['GET /apps/a1/device'] = { releases: [], assigned: [], history: [] }
    await show(<DeviceReview account="me" app="a1" admin={false} done={() => {}} />)
    expect(page()).toBe('')
    await show(<DeviceReview key="admin" account="boss" app="a1" admin done={() => {}} />)
    await shows('This app has no screen release.')
  })
})

const screen = { id: 't1', kind: 'panel-480', name: 'Door', campus: 'Tashkent', location: 'Hall', status: 'new', online: false, cameras: [] as string[], apps: {} }
const list = (extra: object = {}) => ({ items: [screen], groups: [], app_names: { a1: 'Rooms' }, ...extra })
const approved = { items: [{ id: 'a1', name: 'Rooms', releases: [{ number: 3, kinds: ['panel-480'], config: {} }, { number: 2, kinds: ['panel-480'], config: {} }] }, { id: 'a2', name: 'Menu', releases: [{ number: 1, kinds: ['browser'], config: {} }] }] }

describe('screens of the school', () => {
  it('adds a screen', async () => {
    routes['GET /admin/terminals'] = list({ items: [] })
    routes['GET /admin/device-apps'] = { items: [] }
    routes['POST /admin/terminals'] = {}
    await show(<Terminals account="boss" />)
    await shows('No screens yet.')
    await click('Add a screen')
    await type('Name', 'Entrance', dialog())
    await type('Campus', 'Samarkand', dialog())
    await type('Kind', 'browser', dialog())
    await submit(field('Name', dialog()))
    expect(sent('POST')[0].body).toEqual({ name: 'Entrance', campus: 'Samarkand', location: '', kind: 'browser' })
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('pairs, adds a camera whose token is shown once, and revokes', async () => {
    routes['GET /admin/terminals'] = list({ items: [{ ...screen, cameras: ['cam-1'], firmware: '1.2', last_seen: '2026-12-01T10:00:00Z' }, { ...screen, id: 't2', name: 'Old', kind: 'browser', status: 'revoked', location: '' }, { ...screen, id: 't3', name: 'Live', online: true, status: 'odd' }] })
    routes['GET /admin/device-apps'] = approved
    routes['POST /admin/terminals/t1/pair'] = {}
    routes['POST /admin/terminals/t1/cameras'] = { token: 'camera-secret' }
    routes['DELETE /admin/terminals/t1/cameras/cam-1'] = {}
    routes['POST /admin/terminals/t1/revoke'] = {}
    await show(<Terminals account="boss" />)
    await shows('Not paired')
    await click('Door')
    expect(button('Pair').disabled).toBe(true)
    await type('Code shown on the screen', 'ABCD-1234')
    await submit(field('Code shown on the screen'))
    expect(field('Code shown on the screen').value).toBe('')
    await click('Add a camera')
    await shows('camera-secret')
    await click('Close', dialog())
    expect(page()).not.toContain('camera-secret')
    await click('Remove cam-1')
    await click('Revoke')
    expect(writes().some(call => call.path.endsWith('revoke'))).toBe(false)
    await click('Confirm')
    expect(writes().map(call => `${call.method} ${call.path.split('/').at(-1)}`)).toEqual(['POST pair', 'POST cameras', 'DELETE cam-1', 'POST revoke'])
    await click('Old')
    expect(find('Revoke')).toBeUndefined()
  })

  it('assigns an approved release with a configuration to a place, and removes assignments', async () => {
    const apps = { a1: { release: 2, config: {} }, zz: { release: 1, config: {} } }
    routes['GET /admin/terminals'] = list({ items: [{ ...screen, apps }], groups: [{ campus: 'Tashkent', location: 'Hall', apps }, { campus: 'Tashkent', location: '', apps }] })
    routes['GET /admin/device-apps'] = approved
    routes['PUT /admin/device-assignments'] = refusal(422, 'Check config')
    routes['POST /admin/device-assignments/remove'] = {}
    await show(<Terminals account="boss" />)
    await shows('Whole campus: Rooms #2, zz #1')
    await click('Remove Rooms')
    await click('Assign an app to this place')
    await type('App name', 'a2', dialog())
    await type('App name', 'a1', dialog())
    await type('Release', '2', dialog())
    await type('Configuration (JSON)', '{oops', dialog())
    expect(button('Save', dialog()).disabled).toBe(true)
    await type('Configuration (JSON)', '{"room": 1}', dialog())
    await submit(field('Release', dialog()))
    expect(dialog().textContent).toContain('Check config')
    routes['PUT /admin/device-assignments'] = {}
    await submit(field('Release', dialog()))
    expect(document.querySelector('dialog')).toBeNull()
    expect(sent('PUT')[1].body).toEqual({ app_id: 'a1', release: 2, config: { room: 1 }, campus: 'Tashkent', location: 'Hall' })
    await click('Door')
    await click('Assign an app')
    await submit(field('Release', dialog()))
    expect(sent('PUT')[2].body).toMatchObject({ terminal_id: 't1', release: 3 })
  })

  it('says when there is nothing approved to assign', async () => {
    routes['GET /admin/terminals'] = list()
    routes['GET /admin/device-apps'] = { items: [] }
    await show(<Terminals account="boss" />)
    await shows('Door')
    await click('Assign an app to this place')
    expect(dialog().textContent).toContain('No approved screen releases yet.')
  })
})

describe('screens without a place, and empty assignments', () => {
  it('groups by campus alone and names nothing for an empty assignment', async () => {
    routes['GET /admin/terminals'] = list({ items: [{ ...screen, location: '' }, { ...screen, id: 't2', name: 'Second' }], groups: [{ campus: 'Tashkent', location: '', apps: {} }, { campus: 'Tashkent', location: 'Hall', apps: {} }] })
    routes['GET /admin/device-apps'] = approved
    routes['PUT /admin/device-assignments'] = {}
    await show(<Terminals account="boss" />)
    await shows('Second')
    expect(page()).not.toContain('Whole campus')
    await click('Second')
    await click('Second')
    expect(find('Assign an app')).toBeUndefined()
    await click(document.querySelector<HTMLElement>('.panel button:not(.text-button)') ?? button('Assign an app to this place'))
  })
})

describe('the files page of Settings', () => {
  it('is reached through the management menu', async () => {
    routes['GET /admin/files'] = { bytes: 0, files: 0, downloaded_bytes: 0, month: '2027-01', items: [] }
    routes['GET /admin/counts'] = {}
    await show(<Management student={{ id: 'boss', nickname: 'boss', global_admin: true, apps: [] } as never} route={{ area: 'admin', page: 'files' }} />)
    await shows('Files of all apps')
    expect(find('Files')?.getAttribute('href')).toBe('/admin/settings/files')
  })
})

describe('hosting of an app', () => {
  it('loads deployments again after a failure and says why a rollback was refused', async () => {
    const version = { version: 1, created_at: '2026-01-01T00:00:00Z', size: 10, active: false, compatibility_date: '2026-01-01', compatibility_flags: ['optional_sign_in'], by_name: null }
    routes['GET /apps/a1/mini/deployments'] = refusal(500, 'No deployments')
    routes['GET /apps/a1/mini/usage'] = { running: false, db_bytes: 2048, kv_bytes: 0, static_bytes: 0, versions: 1, requests_today: 0 }
    routes['GET /apps/a1/mini/logs'] = { items: [] }
    await show(<Hosting id="a1" account="me" />)
    await shows('No deployments')
    expect(page()).toContain('Stopped when idle')
    routes['GET /apps/a1/mini/deployments'] = { items: [version, { ...version, version: 2, active: true, compatibility_date: undefined, compatibility_flags: undefined }] }
    await click('Try again')
    await shows('optional_sign_in')
    routes['POST /apps/a1/mini/rollback'] = refusal(409, 'This app is not active')
    await click('Roll back')
    await click('Roll back', dialog())
    await shows('This app is not active')
  })
})

describe('configuration of a screen app', () => {
  const schema = { type: 'object', required: ['rooms'], properties: { rooms: { type: 'array', title: 'Rooms shown', items: { type: 'integer' } }, greeting: { type: 'string', title: 'Greeting' }, big: { type: 'boolean', title: 'Big letters' } } }

  it('builds the form from the schema, with rooms picked by name', async () => {
    routes['GET /admin/terminals'] = { items: [], groups: [], app_names: {} }
    routes['GET /admin/device-apps'] = { items: [{ id: 'a1', name: 'Booking', releases: [{ number: 1, kinds: ['panel-480'], config: schema }] }] }
    routes['GET /admin/device-apps/a1/1/options'] = { options: { rooms: [{ value: 3, title: 'Khiva' }, { value: 4, title: 'Bukhara' }] } }
    routes['GET /admin/terminals'] = { items: [{ id: 's1', kind: 'panel-480', name: 'Door', campus: 'Tashkent', location: '', status: 'active', online: true, cameras: [], apps: {} }], groups: [], app_names: {} }
    routes['PUT /admin/device-assignments'] = {}
    await show(<Terminals account="boss" />)
    await click('Assign an app to this place')
    await shows('Khiva')
    await click(field<HTMLInputElement>('Khiva'))
    await type('Greeting', 'Hi')
    await click(field<HTMLInputElement>('Big letters'))
    await submit(field('Greeting'))
    expect(sent('PUT')[0].body).toMatchObject({ app_id: 'a1', release: 1, config: { rooms: [3], greeting: 'Hi', big: true } })
  })
})

describe('back from setting up Face ID for a screen', () => {
  it('signs the screen in without another tap, only when registering', async () => {
    sessionStorage.setItem('21id:terminal-login', 'code')
    sessionStorage.setItem('21id:terminal-return', 'code')
    routes['POST /terminal-login/preview'] = { terminal: { name: 'Door', campus: 'Tashkent', location: '' }, intent: 'register', face_enrolled: true }
    routes['POST /terminal-login/approve'] = { ok: true }
    await show(<TerminalLogin account="me" />)
    await shows('Done. The screen is signing you in.')
    expect(sessionStorage.getItem('21id:terminal-return')).toBeNull()
  })
})
