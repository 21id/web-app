import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'

afterEach(() => vi.unstubAllGlobals())

function fetchMock(status = 200, body: unknown = {}) {
  const fake = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(async () => Response.json(body, { status }))
  vi.stubGlobal('fetch', fake)
  return fake
}

describe('student API', () => {
  it('uses same-origin URLs and binds authenticated requests to the Telegram launch', async () => {
    const fetch = fetchMock()
    vi.stubGlobal('window', { Telegram: { WebApp: { initData: 'user=7&hash=example-hash' } } })

    await api('/me')
    await api('/p/123')
    await api('/login', 'POST', { init_data: 'user=7&hash=example-hash' })

    expect(fetch.mock.calls.map(([url]) => url)).toEqual(['/api/me', '/api/p/123', '/api/login'])
    const [me, profile, login] = fetch.mock.calls.map(([, init]) => new Headers(init.headers))
    expect(me.get('X-21ID-Launch')).toBe('example-hash')
    expect(me.has('X-21ID')).toBe(false)
    expect(profile.has('X-21ID-Launch')).toBe(false)
    expect(login.has('X-21ID-Launch')).toBe(false)
    expect(login.get('X-21ID')).toBe('1')
  })

  it('lets the browser build the multipart content type for photos', async () => {
    const fetch = fetchMock()
    const data = new FormData()
    data.append('file', new Blob(['image'], { type: 'image/jpeg' }), 'profile.jpg')
    await api('/photo', 'POST', data, 'student-id')

    const [url, request] = fetch.mock.calls[0]
    expect(url).toBe('/api/photo')
    expect(request.body).toBe(data)
    const headers = new Headers(request.headers)
    expect(headers.get('X-21ID')).toBe('1')
    expect(headers.get('X-21ID-Account')).toBe('student-id')
    expect(headers.has('Content-Type')).toBe(false)
  })

  it('reports an ended session once per refused request, but not a refused sign-in', async () => {
    fetchMock(401, { detail: 'Sign in to continue' })
    const dispatchEvent = vi.fn()
    vi.stubGlobal('window', { dispatchEvent })
    await expect(api('/me/contacts')).rejects.toMatchObject({ status: 401 })
    await expect(api('/login', 'POST', {})).rejects.toMatchObject({ status: 401 })
    await expect(api('/me/reauth/telegram', 'POST', {})).rejects.toMatchObject({ status: 401 })
    expect(dispatchEvent).toHaveBeenCalledOnce()
  })

  it('prefers the text of a known error code to the server message', async () => {
    fetchMock(409, { code: 'nothing_to_share', message: 'internal wording' })
    await expect(api('/students/a/actions', 'POST', {})).rejects.toMatchObject({ code: 'nothing_to_share', message: 'Add a contact first.' })
  })

  it('preserves the server status and user-facing error message', async () => {
    fetchMock(409, { detail: 'Only pending requests can be edited' })
    await expect(api('/apps/example', 'PUT', {})).rejects.toMatchObject({ status: 409, message: 'Only pending requests can be edited' })
  })
})
