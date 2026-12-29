// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { answer, button, click, dialog, field, find, held, page, refusal, routes, sent, setup, show, shows, submit, type, until, writes } from '../../../test/harness'
import { CampusTribes } from '../management-sections'
import { Communities } from './communities'

setup()

const base = '/admin/communities'
const rules = { campuses: ['Tashkent'], tribes: [], waves: [], student_ids: [], nicknames: ['neo'], education: ['core'] }
const settings = { title: 'Chess', description: 'Boards', core_allowed: true, intensive_allowed: false, is_configured: true, category: 'Games', id_topic_id: 7, moderation: { anti_spam: true, captcha: true, warn_action: 'ban' } }
const group = { role: 'owner', settings, managers: ['kim'], automatic: ['@boss'], campus: { Tashkent: 5 }, current: 5, former: 0, history: [], visibility: 'private', logo_url: null, description: '', handle: null, links: [] }
const groupings = { groups: [{ id: 'g 1', name: 'Games', names: { ru: 'Игры' }, kind: 'project' }], selected: ['g 1'] }

function detail(overrides: object = {}) {
  routes[`GET ${base}/c1`] = { ...group, ...overrides }
  routes[`GET ${base}/c1/groups`] = groupings
  routes[`GET ${base}/c1/join-links`] = { links: [], jobs: [] }
}
const panel = (name: string) => button(name).closest('section')!

describe('one community', () => {
  it('keeps a manager when the removal is cancelled or refused', async () => {
    detail()
    routes[`POST ${base}/c1/manager`] = refusal(409, 'The last manager cannot be removed')
    await show(<Communities account="boss" admin id="c1" />)
    await until(() => find('Remove'))
    await click('Remove')
    expect(await answer(false)).toBe('Remove manager kim?')
    expect(writes()).toEqual([])
    await click('Remove')
    await answer(true)
    await shows('The last manager cannot be removed')
    expect(sent('POST')[0].body).toEqual({ nickname: 'kim', remove: true })
    expect(find('Remove')).toBeTruthy()
  })

  it('saves only the settings this role may change', async () => {
    detail()
    routes[`POST ${base}/c1/settings`] = {}
    await show(<Communities account="boss" admin id="c1" />)
    await until(() => find('Save settings'))
    await type(field('Title', panel('Save settings')), 'Chess club')
    await type(field('Category'), 'Sport')
    await submit(button('Save settings'))
    expect(sent('POST')[0].body).toEqual({
      title: 'Chess club', description: 'Boards', id_topic_id: 7, is_configured: true, core_allowed: true, intensive_allowed: false, category: 'Sport',
      moderation: { anti_spam: true, anti_bots: false, delete_service_messages: false, captcha: true, captcha_timeout: 120, warn_limit: 3, warn_action: 'ban' },
    })
    await shows('Saved')
  })

  it('gives a manager moderation but no ownership controls', async () => {
    detail({ role: 'manager' })
    routes[`POST ${base}/c1/settings`] = refusal(403, 'Managers cannot do that')
    await show(<Communities account="boss" admin={false} id="c1" />)
    await until(() => find('Save settings'))
    expect(find('Assign manager')).toBeUndefined()
    expect(find('promote')).toBeUndefined()
    expect(page()).not.toContain('Private join links')
    await submit(button('Save settings'))
    expect(Object.keys(sent('POST')[0].body as object)).toEqual(['moderation'])
    await shows('Managers cannot do that')
  })

  it('asks before banning, and sends each moderation action with its own fields', async () => {
    detail()
    routes[`POST ${base}/c1/moderate`] = {}
    await show(<Communities account="boss" admin={false} id="c1" />)
    await until(() => find('warn'))
    const form = () => field('Member').closest('form')!
    await click('ban', form())
    await type(field('Member'), '@troll')
    await type(field('Reason', form()), 'spam')
    await submit(form())
    await answer(false)
    expect(writes()).toHaveLength(0)
    await submit(form())
    expect(await answer(true)).toBe('Ban @troll?')
    await click('mute', form())
    await type(field('Duration in seconds'), '600')
    await submit(form())
    await click('promote', form())
    await click(field('pin messages'))
    await submit(form())
    expect(sent('POST').map(call => call.body)).toMatchObject([
      { action: 'ban', nickname: '@troll', reason: 'spam', duration_seconds: 3600 },
      { action: 'mute', duration_seconds: 600 },
      { action: 'promote', permissions: ['can_pin_messages'] },
    ])
  })

  it('shows the announcement for review and sends the confirmed audience once', async () => {
    detail()
    const slow = held()
    routes[`POST ${base}/c1/announce`] = slow.route
    await show(<Communities account="boss" admin={false} id="c1" />)
    await until(() => find('Review message'))
    await click('former', panel('Review message'))
    await shows('0 former members who opted in')
    expect(button('Review message').disabled).toBe(true)
    await click('current', panel('Review message'))
    await type(field('Announcement'), 'Meet at six')
    await submit(button('Review message'))
    expect(writes()).toHaveLength(0)
    await click('Close', dialog())
    await submit(button('Review message'))
    await click('Send to 5 current members')
    await slow.release()
    expect(sent('POST')).toHaveLength(1)
    expect(sent('POST')[0].body).toEqual({ audience: 'current', confirmed_count: 5, text: 'Meet at six' })
    expect(document.querySelector('dialog')).toBeNull()
  })

  it('assigns groupings in the reader’s language', async () => {
    detail()
    routes[`PATCH ${base}/c1/groups`] = refusal(500, 'Not saved')
    await show(<Communities account="boss" admin id="c1" />)
    await until(() => find('Save group assignments'))
    await submit(button('Save group assignments'))
    expect(sent('PATCH')[0].body).toEqual({ group_ids: ['g 1'] })
    await shows('Not saved')
  })

  it('creates, copies, edits and revokes private join links', async () => {
    detail()
    const link = { id: 'l 1', label: 'Friends', url: 'https://21id.uz/join/x', enabled: true, rules, expires_at: '2030-01-01T00:00:00Z', max_uses: 10, uses: 2 }
    routes[`GET ${base}/c1/join-links`] = {
      links: [link, { ...link, id: 'l2', label: 'Old', enabled: false }, { ...link, id: 'l3', label: 'Late', expires_at: '2020-01-01T00:00:00Z' }, { ...link, id: 'l4', label: 'Full', uses: 10, max_uses: 10, expires_at: null, url: null }, { ...link, id: 'l5', label: 'Open', max_uses: null }],
      jobs: [{ id: 'j', label: 'Queued', status: 'pending', created_at: '2026-01-01T00:00:00Z', rules }, { id: 'k', label: 'Made', status: 'done', created_at: '', rules }],
    }
    routes[`POST ${base}/c1/join-links`] = {}
    routes[`PATCH ${base}/c1/join-links/l%201`] = {}
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText }, language: 'en' })
    await show(<Communities account="boss" admin={false} id="c1" />)
    await shows('Used 2 of 10')
    for (const state of ['Active', 'Revoked', 'Expired', 'Used up', 'No use limit', 'No expiry', 'Waiting for the bot']) await shows(state)
    expect(page()).not.toContain('Made')
    await click('Copy')
    expect(writeText).toHaveBeenCalledWith(link.url)
    await shows('Copied')
    await click('Revoke link')
    await answer(false)
    expect(writes()).toHaveLength(0)
    await click('Revoke link')
    await answer(true)
    expect(sent('PATCH')[0].body).toEqual({ enabled: false })
    await until(() => !button('Save link rules').disabled)
    await submit(button('Save link rules'))
    expect(sent('PATCH')[1].body).toEqual({ rules })
    await until(() => !button('Create link').disabled)
    const form = button('Create link').closest('form')!
    await type(field('Label', form), 'Newcomers')
    await type(field('Valid for days', form), '7')
    await type(field('Campus names', form), 'Tashkent, Samarkand\nTashkent')
    await click(field('Intensive', form))
    await submit(form)
    expect(sent('POST')[0].body).toMatchObject({ label: 'Newcomers', expires_in_days: 7, max_uses: null, rules: { campuses: ['Tashkent', 'Samarkand'], education: ['intensive'] } })
    const before = sent('GET', `${base}/c1/join-links`).length
    await click('Refresh link status')
    expect(sent('GET', `${base}/c1/join-links`).length).toBe(before + 1)
  })
})

describe('the list of communities', () => {
  const listed = { id: 'c 1', title: 'Chess', role: 'owner', visibility: 'private', logo_url: null }

  it('lets an owner create, attach and opt back in', async () => {
    history.replaceState(null, '', '/communities/manage')
    routes[`GET ${base}`] = call => ({ rows: call.query.get('q') ? [] : [listed], former: [{ id: 'old', title: 'Go', role: 'member', opt_in: false }, { id: 'o2', title: 'Art', role: 'member', opt_in: true }], drafts: [{ id: 'd1', title: 'Draft', role: 'owner' }], next: null })
    const slow = held({ url: 'https://t.me/x' })
    routes[`POST ${base}`] = slow.route
    routes[`POST ${base}/d1/attach`] = refusal(429, 'Try later')
    routes[`POST ${base}/old/subscription`] = {}
    await show(<Communities account="boss" admin={false} />)
    await shows('Chess')
    expect(find('Unsubscribe')).toBeTruthy()
    await type(field('Community name'), 'Robotics')
    await submit(button('Create community'))
    await submit(button('Create community'))
    await slow.release()
    expect(sent('POST', base)).toHaveLength(1)
    expect(sent('POST', base)[0].body).toEqual({ title: 'Robotics' })
    await until(() => document.querySelector('a[href="https://t.me/x"]'))
    await click('Attach Draft')
    await shows('Try later')
    await click('Opt in')
    expect(sent('POST', `${base}/old/subscription`)[0].body).toEqual({ enabled: true })
    await type(field('Search communities'), 'zzz')
    await submit(field('Search communities'))
    expect(location.search).toBe('?q=zzz')
    await shows('No communities match your search.')
  })

  it('lets an administrator decide suggestions, rejecting only with a reason', async () => {
    routes[`GET ${base}`] = { rows: [], former: [], drafts: [], next: null }
    routes['GET /admin/community-groups'] = []
    const suggestion = { id: 'sg', user_id: 'u1', nickname: 'neo', title: 'Robots', link: 'https://t.me/robots', note: 'Please', created_at: '' }
    routes['GET /admin/community-suggestions'] = { items: [suggestion, { ...suggestion, id: 'sg2', title: 'Plain', link: 'javascript:alert(1)', note: '' }], next: 'n' }
    routes['POST /admin/community-suggestions/sg'] = {}
    await show(<Communities account="boss" admin />)
    await shows('Robots')
    expect(document.querySelector('a[href^="javascript"]')).toBeNull()
    await click('approve')
    await answer(false)
    expect(writes()).toHaveLength(0)
    await click('approve')
    await answer(true)
    await click('reject')
    await type(field<HTMLTextAreaElement>('Reason', dialog()), 'duplicate')
    await submit(dialog().querySelector('textarea')!)
    expect(sent('POST').map(call => call.body)).toEqual([{ decision: 'approve' }, { decision: 'reject', reason: 'duplicate' }])
    await click('Next')
    expect(sent('GET', '/admin/community-suggestions').at(-1)!.query.get('after')).toBe('n')
    await click('Previous')
  })

  it('edits and deletes groupings with every community listed', async () => {
    routes[`GET ${base}`] = call => call.query.get('limit') ? (call.query.get('after') ? { rows: [{ ...listed, id: 'c2', title: 'Go' }], next: null } : { rows: [listed], next: 'p2' }) : { rows: [], former: [], drafts: [], next: null }
    routes['GET /admin/community-suggestions'] = { items: [], next: null }
    routes['GET /admin/community-groups'] = [{ id: 'g 1', name: 'Games', kind: 'project', community_ids: ['c2'] }]
    routes['PATCH /admin/community-groups/g%201'] = {}
    routes['DELETE /admin/community-groups/g%201'] = {}
    routes['POST /admin/community-groups'] = {}
    await show(<Communities account="boss" admin />)
    await until(() => find('Delete grouping'))
    await shows('No suggestions waiting.')
    const save = () => [...document.querySelectorAll<HTMLButtonElement>('button')].filter(node => node.textContent === 'Save grouping')
    await type(field('Name (Russian)'), 'Игры')
    await submit(save()[0])
    expect(sent('PATCH')[0].body).toEqual({ name: 'Games', names: { ru: 'Игры' }, kind: 'project', community_ids: ['c2'] })
    await until(() => find('Delete grouping') && !button('Delete grouping').disabled)
    await click('Delete grouping')
    await answer(false)
    expect(sent('DELETE')).toHaveLength(0)
    await click('Delete grouping')
    await answer(true)
    expect(sent('DELETE')).toHaveLength(1)
    await until(() => save().length === 2 && !save()[1].disabled)
    const form = save()[1].closest('form')!
    await type(field('Name', form), 'New')
    await submit(form)
    expect(sent('POST', '/admin/community-groups')[0].body).toEqual({ name: 'New', names: {}, kind: 'project', community_ids: [] })
  })
})

describe('campus tribes', () => {
  it('saves artwork and lists the school’s tribe ids', async () => {
    routes['GET /admin/tribes'] = { campuses: ['Tashkent'], tribes: [{ campus: 'Tashkent', tribe: 'Owls', color: '#112233', svg: '<svg/>' }], school_tribes: [{ campus: 'Tashkent', tribe_id: '99', tribe: 'Owls' }], school_tribes_truncated: true }
    routes['PATCH /admin/tribes'] = {}
    await show(<CampusTribes account="boss" />)
    await shows('Showing the first 200')
    await submit(button('Save artwork'))
    expect(sent('PATCH')[0].body).toEqual({ campus: 'Tashkent', tribe: 'Owls', color: '#112233', svg: '<svg/>' })
    expect(document.querySelector('img')?.getAttribute('alt')).toBe('Owls artwork')
    routes['GET /admin/tribes'] = { campuses: [], tribes: [], school_tribes: [], school_tribes_truncated: false }
    await click('Refresh campus tribes')
    await shows('No tribe artwork configured.')
  })
})
