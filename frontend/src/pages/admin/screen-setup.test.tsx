// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { button, click, dialog, field, find, offline, page, refusal, routes, sent, setup, show, shows, submit, type } from '../../../test/harness'
import { faceReturn, TerminalLogin } from '../terminal-login'
import { HostingLimits } from './hosting-limits'
import { ScreenFaceSetting } from './screen-face'
import { Terminals } from './terminals'

setup()

const config = {
  type: 'object', required: ['rooms', 'title'],
  properties: {
    title: { type: 'string', title: 'Heading' },
    limit: { type: 'integer' },
    ratio: { type: 'number' },
    quiet: { type: 'boolean', title: 'Quiet' },
    floors: { type: 'array', items: { type: 'integer', enum: [1, 2] } },
    tags: { type: 'array', items: { type: 'string' } },
    seats: { type: 'array', items: { type: 'number' } },
    mode: { enum: ['day', 'night'] },
    rooms: { type: 'array', title: 'Rooms' },
    other: { type: 'object' },
  },
}
const screen = { id: 't1', kind: 'panel-480', name: 'Door', campus: 'Tashkent', location: '', status: 'new', online: false, cameras: [], apps: {} }

describe('the form made from a configuration schema', () => {
  it('builds the configuration from the controls and drops what is emptied', async () => {
    routes['GET /admin/terminals'] = { items: [screen], groups: [], app_names: {} }
    routes['GET /admin/device-apps'] = { items: [{ id: 'a1', name: 'Booking', releases: [{ number: 1, kinds: ['panel-480'], config }] }] }
    routes['GET /admin/device-apps/a1/1/options'] = { options: { rooms: [{ value: 'r1', title: 'Blue room' }, { value: 'r2', title: 'Red room' }] } }
    routes['PUT /admin/device-assignments'] = {}
    await show(<Terminals account="boss" />)
    await shows('Door')
    await click('Door')
    await click('Assign an app')
    await shows('Blue room')
    const box = (text: string) => [...dialog().querySelectorAll('label')].find(node => node.textContent?.trim() === text)!.querySelector('input')!
    const written = () => JSON.parse(field<HTMLTextAreaElement>('Configuration (JSON)', dialog()).value)
    await type('Heading', 'Rooms here', dialog())
    await type('limit', '3', dialog())
    await type('ratio', '0.5', dialog())
    await click(box('Quiet'))
    await click(box('Blue room'))
    await click(box('Red room'))
    await click(box('Blue room'))
    await click(box('2'))
    await type(dialog().querySelectorAll('textarea')[0], ' a \n\nb ')
    await type(dialog().querySelectorAll('textarea')[1], '4\nx')
    await type('mode', 'night', dialog())
    expect(written()).toEqual({ title: 'Rooms here', limit: 3, ratio: 0.5, quiet: true, rooms: ['r2'], floors: [2], tags: ['a', 'b'], seats: [4, 'x'], mode: 'night' })
    await type('Heading', '', dialog())
    await type('limit', '', dialog())
    await type('mode', '', dialog())
    await click(box('Red room'))
    await click(box('Quiet'))
    await submit(field('Release', dialog()))
    expect(sent('PUT')).toHaveLength(0)
    await type('Heading', 'Again', dialog())
    await submit(field('Release', dialog()))
    expect(sent('PUT')[0].body).toMatchObject({ app_id: 'a1', release: 1, config: { title: 'Again', ratio: 0.5, quiet: false, floors: [2], tags: ['a', 'b'], seats: [4, 'x'] }, terminal_id: 't1' })
  })
})

describe('what an administrator gives a hosted app', () => {
  const row = { hosted: true, db_mb: null, containers: null, reserved: false, global_admin: false, mail: false }

  it('sends numbers, and null for the platform default', async () => {
    routes['GET /admin/apps/a1/hosting'] = row
    routes['PUT /admin/apps/a1/hosting'] = {}
    await show(<HostingLimits id="a1" account="boss" />)
    await type('Database size, MB', '200')
    await click(field('Keep a place for this app'))
    await click(field('Let this app send invitations by e-mail from 21ID'))
    await submit(field('Database size, MB'))
    expect(sent('PUT')[0].body).toEqual({ db_mb: 200, containers: null, reserved: true, global_admin: false, mail: true })
    expect(sent('GET')).toHaveLength(2)
  })

  it('shows what is set, and says why saving was refused', async () => {
    routes['GET /admin/apps/a1/hosting'] = { ...row, db_mb: 100, containers: 3, reserved: true, global_admin: true }
    routes['PUT /admin/apps/a1/hosting'] = refusal(409, 'No free place')
    await show(<HostingLimits id="a1" account="boss" />)
    expect(field('Containers of this owner at once').value).toBe('3')
    await submit(field('Database size, MB'))
    await shows('No free place')
    expect(sent('GET')).toHaveLength(1)
  })

  it('offers an app that is not hosted only the administrator mark', async () => {
    routes['GET /admin/apps/a1/hosting'] = { ...row, hosted: false }
    await show(<HostingLimits id="a1" account="boss" />)
    expect(page()).toContain('global administrator')
    expect(page()).not.toContain('Database size')
  })
})

describe('face alone at screens', () => {
  const toggle = () => document.querySelector<HTMLElement>('[aria-label="Face alone signs in at screens"]')!

  it('changes only when the server agrees', async () => {
    routes['GET /admin/security'] = { screen_face_alone: false }
    routes['PUT /admin/security'] = refusal(403, 'Confirm first')
    await show(<ScreenFaceSetting account="boss" />)
    await click(toggle())
    await shows('Confirm first')
    expect(toggle().getAttribute('aria-checked') ?? String((toggle() as HTMLInputElement).checked)).toBe('false')
    routes['PUT /admin/security'] = {}
    await click(toggle())
    expect(sent('PUT').at(-1)!.body).toEqual({ screen_face_alone: true })
    expect(page()).not.toContain('Confirm first')
  })
})

describe('the phone side of a screen code', () => {
  const preview = { terminal: { name: 'Door', campus: 'Tashkent', location: 'Hall' }, intent: 'register', face_enrolled: false }

  it('explains a missing code', async () => {
    await show(<TerminalLogin account="me" />)
    expect(page()).toContain('This sign-in code has expired.')
    expect(page()).toContain('Scan the code on the screen again.')
  })

  it('remembers the code while Face ID is set up, then signs the screen in by itself', async () => {
    history.replaceState(null, '', '/terminal-login#abc')
    routes['POST /terminal-login/preview'] = preview
    await show(<TerminalLogin account="me" />)
    const link = find('Set up Face ID')!
    link.addEventListener('click', event => event.preventDefault())
    await click(link)
    expect(sessionStorage.getItem(faceReturn)).toBe('abc')
    routes['POST /terminal-login/preview'] = { ...preview, face_enrolled: true }
    routes['POST /terminal-login/approve'] = {}
    await show(<TerminalLogin key="back" account="me" />)
    await shows('Done. The screen is signing you in.')
    expect(sent('POST', '/terminal-login/approve')[0].body).toEqual({ code: 'abc' })
    expect(sessionStorage.getItem(faceReturn)).toBeNull()
  })

  it('reports a refused approval and a lost network', async () => {
    history.replaceState(null, '', '/terminal-login#abc')
    routes['POST /terminal-login/preview'] = { ...preview, intent: 'signin', terminal: { name: 'Door', campus: 'Tashkent', location: '' } }
    routes['POST /terminal-login/approve'] = refusal(410, 'This code was already used.')
    await show(<TerminalLogin account="me" />)
    await click('Sign me in on this screen')
    await shows('This code was already used.')
    routes['POST /terminal-login/approve'] = offline()
    await click(button('Sign me in on this screen'))
    expect(page()).not.toContain('Done.')
    routes['POST /terminal-login/preview'] = offline()
    await show(<TerminalLogin key="again" account="me" />)
    await shows('Scan the code on the screen again.')
  })

  it('does not approve by itself when the code was only for signing in', async () => {
    history.replaceState(null, '', '/terminal-login#xyz')
    sessionStorage.setItem(faceReturn, 'xyz')
    routes['POST /terminal-login/preview'] = { ...preview, intent: 'signin', face_enrolled: true }
    await show(<TerminalLogin account="me" />)
    expect(find('Set up Face ID')).toBeUndefined()
    expect(sent('POST', '/terminal-login/approve')).toHaveLength(0)
    expect(sessionStorage.getItem(faceReturn)).toBeNull()
  })
})
