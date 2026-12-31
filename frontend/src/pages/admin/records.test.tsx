// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { Student } from '../../api'
import { lastDays } from '../../api-admin'
import type { Broadcast } from '../../api-admin'
import { managementRoute } from '../../management-routes'
import { answer, button, click, dialog, field, find, held, page, refusal, routes, sent, setup, settle, show, shows, submit, type, until, writes } from '../../../test/harness'
import { Management } from '../management'
import { MessageEditor } from './message-editor'

setup()

const admin = { id: 'boss', global_admin: true, apps: [] } as unknown as Student
const facets = { campuses: [{ value: 'Tashkent', count: 3 }], waves: [{ value: 'W1', campus: 'Tashkent', count: 3 }], parallels: [] }
const at = async (path: string, student = admin) => {
  history.replaceState(null, '', path)
  const route = managementRoute(location.pathname, new URLSearchParams(location.search), student.global_admin)!
  routes['GET /admin/counts'] ??= {}
  await show(<Management student={student} route={route} />)
}
const because = async (text: string) => {
  await type(field<HTMLTextAreaElement>('Reason', dialog()), text)
  await submit(dialog().querySelector('textarea')!)
}

describe('the administration shell', () => {
  it('keeps a student out without asking the server anything', async () => {
    await show(<Management student={{ id: 'u', apps: [] } as unknown as Student} route={{ area: 'admin', page: 'students' }} />)
    await shows('Administrator access required')
    expect(sent('GET')).toHaveLength(0)
  })

  it('rewrites an old address and badges what waits for review', async () => {
    routes['GET /admin/counts'] = { card_applications: 120, apps: 1, app_changes: 2, reports: 4 }
    routes['GET /admin/overview'] = refusal(500, 'No overview')
    await at('/admin?section=students')
    expect(location.pathname).toBe('/admin/students')
    await until(() => document.querySelector('.manage-badge'))
    expect([...document.querySelectorAll('.manage-badge')].map(node => node.textContent)).toEqual(['99+', '3', '4'])
  })

  it('offers a way back from an unknown page', async () => {
    await at('/admin/nothing')
    await shows('Page unavailable')
    expect(find('← Administration')?.getAttribute('href')).toBe('/admin')
  })
})

describe('the overview', () => {
  const days = lastDays(30)
  const overview = {
    students: { total: 12, by_campus: [{ campus: '', total: 1, waves: [{ wave: '', count: 1 }] }, { campus: 'Tashkent', total: 11, waves: [{ wave: 'W1', count: 11 }] }] },
    registrations: [{ day: days[29], count: 2 }], sign_ins: [{ day: days[29], ok: 4, failed: 6 }],
    bot_blocked: 1, queues: { notifications: 1, peer_actions: 2, sync_jobs: 3, broadcast_deliveries: 4 },
    school21: { configured: true, signed_in: false, login_failing: true, privileged_reads: true }, hosting: { configured: false, hosted_apps: 0 },
  }

  it('lists what needs attention with links to it', async () => {
    routes['GET /admin/counts'] = { card_applications: 2, community_suggestions: 1, notification_templates: 3, reports: 4, app_actions: 1 }
    routes['GET /admin/overview'] = overview
    await at('/admin')
    await shows('School 21 rejects the service account.')
    for (const text of ['Failed sign-ins today: 6', 'Card applications to review: 2', 'App requests to review: 1', 'Community suggestions: 1', 'Open reports: 4', 'Sign-in failing', 'No campus', 'No wave']) await shows(text)
  })

  it('says when all is well', async () => {
    routes['GET /admin/overview'] = { ...overview, sign_ins: [], school21: { configured: true, signed_in: true, login_failing: false, privileged_reads: false }, hosting: { configured: true, hosted_apps: 2 } }
    await at('/admin')
    await shows('Nothing needs attention.')
    await shows('Signed in')
  })

  it('warns that School 21 is not set up', async () => {
    routes['GET /admin/overview'] = { ...overview, school21: { configured: false, signed_in: false, login_failing: false, privileged_reads: false } }
    await at('/admin')
    await shows('School 21 sign-in is not configured.')
  })
})

describe('logs', () => {
  const event = { id: 'e1', at: '2026-01-01T00:00:00Z', action: 'auth.sign_in', outcome: 'failed', service: 'web', method: 'passkey', reason: 'wrong key', app: null, ip: '10.0.0.1', device: null, user_agent: null, place: 'Tashkent', actor: { id: 'a', nickname: '', admin: true }, meta: {}, student: { id: 's1', nickname: 'neo', campus: 'Tashkent' } }

  it('filters the sign-in log, keeping the exact time a link carried', async () => {
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/sign-ins'] = call => ({ items: call.query.get('method') === 'qr' ? [] : [event, { ...event, id: 'e2', outcome: 'ok', method: null, student: null }], next: call.query.get('after') ? null : 'n1' })
    await at('/admin/sign-ins?outcome=failed&from=2026-01-02T00:00:00Z&campus=Gone')
    await shows('wrong key')
    expect(sent('GET', '/admin/sign-ins')[0].query.get('from')).toBe('2026-01-02T00:00:00Z')
    await click('Next')
    expect(location.search).toContain('after=n1')
    await click('Previous')
    await type(field('Method'), 'qr')
    await submit(field('Method'))
    await shows('No matching events.')
    const query = sent('GET', '/admin/sign-ins').at(-1)!.query
    expect([query.get('method'), query.get('from'), query.get('campus')]).toEqual(['qr', '2026-01-02T00:00:00Z', 'Gone'])
  })

  it('shows one student’s sign-ins and activity', async () => {
    const student = { id: 's1', nickname: 'neo', memberships: [], pending: [], actions: [], sync_job: null }
    routes['GET /admin/students/s1'] = student
    routes['GET /admin/students/s1/sign-ins'] = { items: [event], next: 'n' }
    routes['GET /admin/students/s1/activity'] = { items: [event, { ...event, id: 'e2', outcome: 'ok', actor: null, method: null, reason: null }], next: null }
    await at('/admin/students/s1?tab=sign-ins')
    await shows('10.0.0.1 · Tashkent')
    await click('Next')
    expect(location.search).toContain('tab=sign-ins')
    await click('Activity', document.querySelector('.section-nav')!)
    await shows('auth.sign_in')
    await shows('Admin')
    await type(field('Direction'), 'by')
    await type(field('To date'), '2026-01-03')
    await submit(field('Direction'))
    const query = sent('GET', '/admin/students/s1/activity').at(-1)!.query
    expect(query.get('side')).toBe('by')
    expect(query.get('to')).toBe(new Date('2026-01-03T23:59:59.999').toISOString())
  })

  it('searches the audit log and pages it', async () => {
    const row = { id: '1', at: '2026-01-01T00:00:00Z', actor_id: 'a', actor: 'boss', subject_id: 's', subject: 'neo', action: 'admin.student.sync', outcome: 'ok', service: 'web', method: null, ip: null, user_agent: 'Safari', meta: { why: 'x' } }
    routes['GET /admin/audit'] = call => ({ items: call.query.get('actor') === 'none' ? [] : [row], next: call.query.get('after') ? null : 'n' })
    await at('/admin/settings/audit')
    await shows('about neo')
    await click('Next')
    await click('Previous')
    await type(field('Who did it'), ' none ')
    await submit(field('Who did it'))
    await shows('No matching events.')
  })

  it('shows tribe membership', async () => {
    routes['GET /admin/card-settings'] = { tribes: [{ campus: 'Tashkent', name: 'Owls', members: 3 }] }
    routes['GET /admin/tribes'] = refusal(500, 'no tribes')
    await at('/admin/settings/tribes')
    await shows('Owls · Tashkent')
    await shows('no tribes')
  })
})

describe('tools', () => {
  it('downloads the export with the chosen filters and shows a refusal in place', async () => {
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/export/students.csv'] = refusal(403, 'Sign in again to export')
    const opened: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { opened.push(this.download) })
    Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => undefined })
    await at('/admin/settings/tools')
    await until(() => page().includes('Tashkent'))
    await type(field('Campus'), 'Tashkent')
    await submit(button('Download CSV'))
    await shows('Sign in again to export')
    expect(sent('GET', '/admin/export/students.csv')[0].query.toString()).toBe('campus=Tashkent')
    expect(sent('GET', '/admin/export/students.csv')[0].account).toBe('boss')
    routes['GET /admin/export/students.csv'] = {}
    await submit(button('Download CSV'))
    await until(() => opened.length)
    expect(opened).toEqual(['students.csv'])
  })
})

const message: Broadcast = {
  id: 'm1', title: 'Exam week', texts: { en: 'Good luck' }, buttons: [], audience: { campuses: [], waves: [], parallels: [] },
  is_default: true, position: 0, status: 'draft', created_by: 'boss', created_at: '2026-01-02T03:00:00Z', started_at: null, finished_at: null, revision: 3,
  counts: { total: 0, delivered: 0, failed: 0, blocked: 0 },
}

describe('message list', () => {
  it('filters by status and reorders what new students receive', async () => {
    const second = { ...message, id: 'm2', title: 'Welcome', position: 1, counts: { total: 2, delivered: 1, failed: 0, blocked: 0 }, status: 'sent' as const }
    routes['GET /admin/broadcasts'] = call => call.query.get('status') === 'canceled' ? { items: [], next: null } : { items: [second, message], next: call.query.get('after') ? null : 'n' }
    routes['PATCH /admin/broadcasts/m1/default'] = {}
    routes['PATCH /admin/broadcasts/m2/default'] = {}
    await at('/admin/messages')
    await shows('1/2')
    expect(button('Move Exam week up').disabled).toBe(true)
    await click('Move Exam week down')
    expect(sent('PATCH').map(call => [call.path, call.body])).toEqual([
      ['/admin/broadcasts/m2/default', { is_default: true, position: 0 }], ['/admin/broadcasts/m1/default', { is_default: true, position: 1 }],
    ])
    await click('Next')
    await click('Previous')
    await click('Canceled')
    await shows('No messages yet.')
    expect(location.search).toBe('?status=canceled')
  })
})

describe('writing a message', () => {
  const counted = { count: 4, blocked: 1 }

  it('creates a draft, tests it on the admin and deletes it after confirmation', async () => {
    const draft = { ...message, id: 'm9', is_default: false }
    routes['GET /admin/students/facets'] = facets
    routes['POST /admin/broadcasts'] = draft
    routes['POST /admin/broadcasts/m9/audience-count'] = counted
    routes['POST /admin/broadcasts/m9/test'] = {}
    routes['DELETE /admin/broadcasts/m9'] = refusal(409, 'Already sending')
    history.replaceState(null, '', '/admin/messages/new')
    await show(<MessageEditor account="boss" id="new" />)
    await shows('Give the message a title.')
    await type(field('Title (only admins see it)'), 'Exam week')
    await type(field('Text in English'), 'Good luck')
    await click('Add button row')
    await type(field('Link'), 'http://no')
    await shows('Every button link must start with https://.')
    await shows('Give every button a label.')
    expect(button('Save draft').disabled).toBe(true)
    await click('Remove button')
    await click('Send to me first')
    await shows('Queued for you. Check Telegram.')
    expect(sent('POST', '/admin/broadcasts')[0].body).toEqual({ title: 'Exam week', texts: { en: 'Good luck' }, audience: { campuses: [], waves: [], parallels: [] } })
    expect(location.pathname).toBe('/admin/messages/m9')
    await settle(300)
    await shows('students match now')
    await click('Delete draft')
    await answer(false)
    expect(sent('DELETE')).toHaveLength(0)
    await click('Delete draft')
    await answer(true)
    await shows('Already sending')
  })

  it('builds rows of styled buttons, keeps a mini-app button on 21ID and sends them with the test', async () => {
    const draft = { ...message, id: 'm9', is_default: false }
    routes['GET /admin/students/facets'] = facets
    routes['GET /mini-apps'] = { items: [{ slug: 'shop', name: 'Shop', test: false }, { slug: 'lab', name: 'Lab', test: true }] }
    routes['POST /admin/broadcasts'] = draft
    routes['POST /admin/broadcasts/m9/audience-count'] = counted
    routes['POST /admin/broadcasts/m9/test'] = {}
    history.replaceState(null, '', '/admin/messages/new')
    await show(<MessageEditor account="boss" id="new" />)
    await type(field('Title (only admins see it)'), 'Exam week')
    await type(field('Text in English'), 'Good luck')
    await click('Add button row')
    await type(field('Type'), 'web_app')
    await type(field('21ID address'), 'https://elsewhere.example/')
    await type(field('Button label in English'), 'Shop')
    await shows('A mini-app button must open a 21ID address.')
    expect(button('Send to me first').disabled).toBe(true)
    await shows('Shop')
    expect([...field<HTMLSelectElement>('Mini-app').options].map(option => option.text)).toEqual(['Typed address', 'Shop'])
    await type(field('Mini-app'), 'https://app.21id.uz/mini/shop')
    await type(field('Style'), 'success')
    await type(field('Custom emoji ID (optional)'), ' 536832 ')
    expect(document.querySelector('.telegram-button')?.getAttribute('data-style')).toBe('success')
    await click('Send to me first')
    await shows('Queued for you. Check Telegram.')
    expect((sent('POST', '/admin/broadcasts')[0].body as { buttons: unknown }).buttons).toEqual([[
      { type: 'web_app', url: 'https://app.21id.uz/mini/shop', labels: { en: 'Shop' }, style: 'success', icon_custom_emoji_id: '536832' },
    ]])
    expect(sent('POST', '/admin/broadcasts/m9/test')).toHaveLength(1)
  })

  it('sends only after the recipients are reviewed, and only once', async () => {
    const draft = { ...message, is_default: false }
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/broadcasts/m1'] = draft
    routes['POST /admin/broadcasts/m1/audience-count'] = counted
    const slow = held({ ...draft, status: 'sending', counts: { total: 4, delivered: 1, failed: 0, blocked: 0 } })
    routes['POST /admin/broadcasts/m1/send'] = slow.route
    routes['POST /admin/broadcasts/m1/cancel'] = { ...draft, status: 'canceled' }
    await show(<MessageEditor account="boss" id="m1" />)
    await until(() => find('Review and send'))
    await click(field('Send to current students now'))
    await click('Review and send')
    expect(dialog().textContent).toContain('All campuses')
    await click('Back', dialog())
    expect(sent('POST', '/admin/broadcasts/m1/send')).toHaveLength(0)
    await click('Review and send')
    await click('Send to 4 students')
    await click(button('Send to 4 students'))
    await slow.release()
    expect(sent('POST', '/admin/broadcasts/m1/send')).toHaveLength(1)
    expect(sent('POST', '/admin/broadcasts/m1/send')[0].body).toEqual({ revision: 3 })
    await shows('Cancel sending')
    await click('Cancel sending')
    await answer(false)
    expect(sent('POST', '/admin/broadcasts/m1/cancel')).toHaveLength(0)
    await click('Cancel sending')
    await answer(true)
    await shows('Canceled')
  })

  it('follows a delivery while it runs', async () => {
    vi.useFakeTimers()
    let status: Broadcast['status'] = 'sending'
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/broadcasts/m1'] = () => ({ ...message, status, counts: { total: 4, delivered: status === 'sent' ? 4 : 1, failed: 0, blocked: 0 } })
    await act(async () => { void show(<MessageEditor account="boss" id="m1" />); await vi.advanceTimersByTimeAsync(10) })
    expect(document.querySelector('[role=progressbar]')?.getAttribute('aria-valuenow')).toBe('25')
    status = 'sent'
    await act(() => vi.advanceTimersByTimeAsync(3100))
    expect(document.querySelector('[role=progressbar]')).toBeNull()
  })

  it('saves only what changed in a default message, turns it off and archives it', async () => {
    const sentOne = { ...message, status: 'sent' as const, buttons: [[{ type: 'url' as const, url: 'https://x.example', labels: { en: 'Open' } }]] }
    routes['GET /admin/students/facets'] = refusal(500, 'no facets')
    routes['GET /admin/broadcasts/m1'] = sentOne
    routes['POST /admin/broadcasts/m1/audience-count'] = counted
    routes['PATCH /admin/broadcasts/m1'] = { ...sentOne, texts: { en: 'Good luck!', ru: 'Удачи' }, revision: 4 }
    routes['PATCH /admin/broadcasts/m1/default'] = { ...sentOne, is_default: false }
    routes['POST /admin/broadcasts/m1/archive'] = { ...sentOne, status: 'archived', is_default: false }
    await show(<MessageEditor account="boss" id="m1" />)
    await shows('no facets')
    await click('RU', document.querySelector('[role=tablist]')!)
    await shows('No text in this language.')
    await type(field('Text in Русский'), 'Удачи')
    await click('Save changes')
    expect(Object.keys(sent('PATCH', '/admin/broadcasts/m1')[0].body as object)).toEqual(['revision', 'texts'])
    await click(field('Show to new students when they join'))
    await click('Turn off for new students')
    expect(sent('PATCH', '/admin/broadcasts/m1/default')[0].body).toEqual({ is_default: false })
    await click('Archive')
    await answer(true)
    await shows('Archived')
    expect(button('Send to me first').disabled).toBe(true)
  })

  it('leaves a message as it was when archiving is cancelled or refused', async () => {
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/broadcasts/m1'] = { ...message, status: 'sent' }
    routes['POST /admin/broadcasts/m1/audience-count'] = counted
    routes['POST /admin/broadcasts/m1/archive'] = refusal(409, 'This message is being sent')
    await show(<MessageEditor account="boss" id="m1" />)
    await until(() => find('Archive'))
    await click('Archive')
    await answer(false)
    expect(sent('POST', '/admin/broadcasts/m1/archive')).toEqual([])
    await click('Archive')
    await answer(true)
    await shows('This message is being sent')
    expect(find('Archive')).toBeTruthy()
    expect(page()).not.toContain('Archived')
  })

  it('turns a draft on for new students after review', async () => {
    const draft = { ...message, is_default: false }
    routes['GET /admin/students/facets'] = facets
    routes['GET /admin/broadcasts/m1'] = draft
    routes['POST /admin/broadcasts/m1/audience-count'] = { count: 0, blocked: 0 }
    routes['PATCH /admin/broadcasts/m1/default'] = refusal(428, 'Confirm it is you', 'confirmation_required')
    await show(<MessageEditor account="boss" id="m1" />)
    await until(() => find('Review and send'))
    await click(field('Show to new students when they join'))
    await click('Review and turn on')
    await click('Turn on', dialog())
    await until(() => dialog()?.querySelector('[role=alert]'))
    expect(sent('PATCH')[0].body).toEqual({ is_default: true })
  })

  it('picks an audience, dropping waves of a removed campus', async () => {
    routes['GET /admin/students/facets'] = { campuses: [...facets.campuses, { value: 'Kazan', count: 1 }], waves: [...facets.waves, { value: 'K1', campus: 'Kazan', count: 1 }], parallels: [] }
    routes['POST /admin/broadcasts'] = { ...message, id: 'm9' }
    routes['POST /admin/broadcasts/m9/audience-count'] = counted
    await show(<MessageEditor account="boss" id="new" />)
    await until(() => page().includes('Kazan'))
    const box = (value: string) => document.querySelector<HTMLInputElement>(`input[value="${value}"]`)!
    await click(box('K1'))
    await click(box('Tashkent'))
    await click(box('W1'))
    await click(box('core'))
    await type(field('Title (only admins see it)'), 't')
    await type(field('Text in English'), 'x')
    await click('Save draft')
    expect((sent('POST', '/admin/broadcasts')[0].body as Broadcast).audience).toEqual({ campuses: ['Tashkent'], waves: ['W1'], parallels: ['core'] })
    expect(writes().length).toBeGreaterThan(0)
  })
})

describe('widget review', () => {
  const widget = {
    id: 'w 1', title: 'Menu', description: 'Lunch', revision: 'r1', status: 'pending', hidden: false, hidden_reason: null, review_reason: 'old', app: { id: 'a1', name: 'Lunch', slug: 'lunch' },
    deployment: 3, scopes: ['profile'], refresh_seconds: 60, content: { entry: 'w.html', data: '/d' }, demo: { a: 1 }, actions: ['approve', 'reject', 'hide'], live_frame_url: null, frame_url: 'https://w.example', sizes: ['small'], size: 'small',
  }

  it('approves at once and rejects only with a reason', async () => {
    routes['GET /admin/widgets'] = call => call.query.get('after') ? { items: [], next: null, total: 0 } : { items: [widget, { ...widget, id: 'w2', title: 'Hidden one', actions: ['show'], hidden: true, content: { entry: 'e' }, refresh_seconds: 0, scopes: [] }], next: 'n', total: 2 }
    routes['POST /admin/widgets/w%201/decision'] = {}
    routes['POST /admin/widgets/w2/decision'] = refusal(409, 'x', 'revision_changed')
    await at('/admin/apps/widgets')
    await until(() => find('Approve'))
    await click('Approve')
    await click('Reject')
    await because('unreadable')
    await click('Hide')
    await click('Cancel', dialog())
    expect(sent('POST').map(call => call.body)).toEqual([{ decision: 'approve', reason: '', revision: 'r1' }, { decision: 'reject', reason: 'unreadable', revision: 'r1' }])
    await click('Show')
    await shows('This changed since you opened it.')
    await click('Next')
    await shows('Nothing to review.')
    await click('Previous')
    await shows('Menu')
  })
})

describe('mini-app review', () => {
  const mini = { id: 'm 1', name: 'Game', owner: 'neo', actions: ['approve', 'reject'], special_scopes: [], reports_open: 2, mini: { source: 'external', url: 'https://g.example', slug: 'game', scopes: ['profile'], scope_reasons: {}, revision: 'v2', position: 0, hidden: false } }

  it('approves, hides, grants and resolves, asking why for anything restrictive', async () => {
    routes['GET /admin/mini-apps'] = { items: [mini], next: null }
    for (const key of ['POST /admin/mini-apps/m%201/decision', 'PATCH /admin/mini-apps/m%201', 'PUT /admin/mini-apps/m%201/special-scopes', 'POST /admin/mini-apps/m%201/reports/resolve']) routes[key] = {}
    await at('/admin/apps/mini')
    await until(() => find('Approve'))
    await click('Approve')
    expect(writes()).toEqual([])
    await answer(true)
    await click('Reject')
    await because('broken page')
    await click('Hide')
    await because('reported')
    await click('Allow all-students access')
    await because('needed here')
    await click('Resolve reports')
    await because('handled it')
    expect(writes().map(call => call.body)).toEqual([
      { decision: 'approve', reason: '', revision: 'v2' }, { decision: 'reject', reason: 'broken page', revision: 'v2' },
      { hidden: true, reason: 'reported' }, { scopes: ['school:students:read'], reason: 'needed here' }, { reason: 'handled it' },
    ])
  })

  it('shows hidden and changed apps and reorders the catalog', async () => {
    const hidden = { ...mini, id: 'b', name: 'Beta', actions: [], reports_open: 0, icon_url: '/i.png', special_scopes: ['school:students:read'], mini: { ...mini.mini, source: 'hosted', url: null, position: 1, hidden: true, hidden_reason: 'spam', change: { ...mini.mini, slug: 'game2' } } }
    routes['GET /admin/mini-apps'] = { items: [hidden, mini], next: 'n' }
    routes['PATCH /admin/mini-apps/b'] = {}
    routes['PATCH /admin/mini-apps/m%201'] = {}
    routes['PUT /admin/mini-apps/b/special-scopes'] = {}
    await at('/admin/apps/mini?status=approved')
    await shows('Changes waiting for review')
    await click('Move Game down')
    expect(sent('PATCH').map(call => call.body)).toEqual([{ position: 0, reason: '' }, { position: 1, reason: '' }])
    await click('Show')
    expect(sent('PATCH').at(-1)!.body).toEqual({ hidden: false, reason: '' })
    await click('Remove all-students access')
    await because('not needed')
    expect(sent('PUT')[0].body).toEqual({ scopes: [], reason: 'not needed' })
    await click('Next')
    await click('Previous')
  })
})
