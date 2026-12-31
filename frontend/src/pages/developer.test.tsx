import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { appBlock, createKey, disconnectApp, errorText, fetchScopes, submitAction, validateAction } from '../api-platform'
import type { ActionInput, AppAction, ScopeInfo } from '../api-platform'
import { ConnectedAppCard, connectedApps } from './connected-apps'
import { ActionCard } from './developer-actions'
import { ConsentPreview, ScopePicker } from './developer-form'
import { KeyList } from './developer-keys'
import { SecretReveal } from './developer-ui'

afterEach(() => vi.unstubAllGlobals())

function stubFetch(status: number, body: unknown) {
  const mock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(body), { status }))
  vi.stubGlobal('fetch', mock)
  return mock
}

const booking: ScopeInfo = { id: 'app.rooms.book', titles: { en: 'book a room' }, descriptions: { en: 'Book in your name.' }, sensitive: true, locked: false, provider: { app_id: 'rooms-id', name: 'Rooms' } }
const texts = { en: 'Book a room', ru: 'a', uz: 'b', uz_new: 'c', tg: 'd' }

describe('consent preview and picker', () => {
  const input = { name: 'Study Buddy', domain: 'example.org', scopes: ['app.rooms.book'], scope_reasons: { 'app.rooms.book': 'Group study' }, privacy_url: '', tos_url: '' }

  it('phrases cross-app actions through the provider and asks for a reason', () => {
    const preview = renderToStaticMarkup(<ConsentPreview input={input} catalog={[booking]} />)
    expect(preview).toContain('Study Buddy wants to book a room through Rooms')
    expect(preview).toContain('Optional, off by default')
    const picker = renderToStaticMarkup(<ScopePicker catalog={[booking]} value={input} change={vi.fn()} />)
    expect(picker).toContain('Through other apps')
    expect(picker).toContain('Sensitive')
    expect(picker).toContain('Group study</textarea>')
  })
})

describe('permission list', () => {
  it('leaves out what only an administrator or 21ID itself can have', async () => {
    const row = { titles: {}, descriptions: {}, sensitive: false, locked: false, provider: null }
    stubFetch(200, [{ ...row, id: 'email', admin_granted: false }, { ...row, id: 'school:students:read', admin_granted: true }, { ...row, id: 'apps:manage' }])
    expect((await fetchScopes()).map(scope => scope.id)).toEqual(['email'])
  })
})

describe('one-time secrets', () => {
  it('shows a new key once; the list only ever has the prefix', async () => {
    stubFetch(201, { id: 'k1', mode: 'test', prefix: '21key_test_ab', key: '21key_test_ab_full_value', created_at: '2026-01-01T00:00:00Z', last_used_at: null, revoked_at: null })
    const fetchMock = vi.mocked(fetch)
    const created = await createKey('app-id', 'test', 'student')
    expect(fetchMock.mock.calls[0]![1]).toMatchObject({ method: 'POST', body: '{"mode":"test"}' })
    expect(renderToStaticMarkup(<SecretReveal title="New API key" value={created.key} done={vi.fn()} />)).toContain('21key_test_ab_full_value')
    // The dialog's opener is disabled by then, so the result itself must be focusable.
    expect(renderToStaticMarkup(<SecretReveal title="New API key" value={created.key} done={vi.fn()} />)).toMatch(/^<div tabindex="-1"/)
    const list = renderToStaticMarkup(<KeyList keys={[created]} busy={false} revoke={vi.fn()} />)
    expect(list).toContain('21key_test_ab…')
    expect(list).not.toContain('full_value')
  })
})

describe('protected and limited operations', () => {
  const failure = (status: number, code: string) => {
    stubFetch(status, { code, message: 'server text' })
    return createKey('app-id', 'live', 'student').catch((error: unknown) => error)
  }

  it('words a failed client secret for translation', async () => {
    expect(errorText(await failure(503, 'secret_unavailable'))).toContain('Could not set the client secret')
  })

  it('explains the pending template limit', async () => {
    expect(errorText(await failure(429, 'too_many_templates'))).toContain('Five templates')
  })
})

describe('action submission', () => {
  const action: AppAction = { id: 'a1', name: 'book', titles: texts, descriptions: texts, sensitive: false, status: 'rejected', review_reason: 'Too vague' }

  it('sends the review request for the action', async () => {
    const fetchMock = stubFetch(200, { ...action, status: 'pending' })
    await submitAction('app-id', 'a1', 'student')
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/apps/app-id/actions/a1')
    expect(fetchMock.mock.calls[0]![1]).toMatchObject({ method: 'PATCH', body: '{"submit":true}' })
  })

  it('surfaces a refused submission', async () => {
    stubFetch(409, { detail: 'Already approved' })
    await expect(submitAction('app-id', 'a1', 'student')).rejects.toThrow('Already approved')
  })

  it('shows the rejection reason and allows another submission; a pending one cannot be resent', () => {
    const rejected = renderToStaticMarkup(<ActionCard action={action} slug="rooms" busy={false} edit={vi.fn()} submit={vi.fn()} />)
    expect(rejected).toContain('Rejected: Too vague')
    expect(rejected).toContain('Submit for review')
    const pending = renderToStaticMarkup(<ActionCard action={{ ...action, status: 'pending', review_reason: null }} slug="rooms" busy={false} edit={vi.fn()} submit={vi.fn()} />)
    expect(pending).not.toContain('Submit for review')
  })

  it('treats a withdrawn action as final', () => {
    const html = renderToStaticMarkup(<ActionCard action={{ ...action, withdrawn_at: '2026-01-01T00:00:00Z' }} slug="rooms" busy={false} edit={vi.fn()} submit={vi.fn()} />)
    expect(html).toContain('cannot be used again')
    expect(html).not.toContain('<button')
  })

  it('requires all five languages and valid codes', () => {
    const input: ActionInput = { slug: 'rooms', name: 'book', titles: texts, descriptions: texts, sensitive: false }
    expect(validateAction(input)).toBe('')
    expect(validateAction({ ...input, titles: { ...texts, tg: ' ' } })).toContain('five languages')
    expect(validateAction({ ...input, name: 'Book Room' })).toContain('action code')
    expect(validateAction({ ...input, slug: 'r' })).toContain('short name')
  })
})

describe('disconnecting an app', () => {
  it('revokes the grant of exactly that client', async () => {
    const fetchMock = stubFetch(200, null)
    await disconnectApp('client / 1', 'student')
    expect(fetchMock.mock.calls[0]![0]).toBe('/api/grants/client%20%2F%201')
    expect(fetchMock.mock.calls[0]![1]).toMatchObject({ method: 'DELETE' })
  })

  it('recognises a blocked sandbox app by its test client id', () => {
    const block = { id: 'b1', kind: 'app' as const, blocked_id: 'app-id', test_client_id: 'test-id', name: 'Study Buddy', created_at: '2026-01-01T00:00:00Z' }
    expect(appBlock([block], 'test-id')).toBe(block)
    expect(appBlock([block], 'app-id')).toBe(block)
    expect(appBlock([block], 'other')).toBeUndefined()
  })

  it('lists each app once with its actions, disconnect and message controls', () => {
    const grant = { client_id: 'c1', name: 'Study Buddy', scopes: ['app.rooms.book'] }
    const rows = connectedApps([grant], [{ ...grant, scopes: ['openid'] }])
    expect(rows).toHaveLength(1)
    const html = renderToStaticMarkup(<ConnectedAppCard app={rows[0]!} catalog={[booking]} busy={false} disconnect={vi.fn()} toggleBlock={vi.fn()} />)
    expect(html).toContain('book a room')
    expect(html).toContain('Through Rooms')
    expect(html).toContain('Disconnect')
    expect(html).toContain('Block messages')
  })
})
