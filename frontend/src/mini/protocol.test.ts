import { describe, expect, it } from 'vitest'
import { startPath } from '../deep-link'
import { moved } from './admin'
import { frameOrigin, miniSlug, readMessage } from './protocol'

const portal = { origin: 'https://app.21id.uz', hostname: 'app.21id.uz' }
const origin = 'https://demo.21app.uz'
const frame = {}
const message = (data: unknown, from: unknown = frame, at = origin) => readMessage({ source: from, origin: at, data }, frame, origin)

describe('frame origin', () => {
  it('allows https apps outside 21id.uz only', () => {
    expect(frameOrigin(`${origin}/start?x=1`, portal)).toBe(origin)
    for (const url of ['https://21id.uz', 'https://docs.21id.uz/a', 'https://app.21id.uz./', 'http://demo.21app.uz', 'javascript:alert(1)', 'data:text/html,x', 'nonsense']) {
      expect(frameOrigin(url, portal), url).toBeNull()
    }
  })

  it('allows plain http only for a local app on a local portal', () => {
    expect(frameOrigin('http://localhost:3000', { origin: 'http://localhost:5173', hostname: 'localhost' })).toBe('http://localhost:3000')
    expect(frameOrigin('http://localhost:3000', portal)).toBeNull()
    expect(frameOrigin('http://localhost:5173/x', { origin: 'http://localhost:5173', hostname: 'localhost' })).toBeNull()
  })
})

describe('app messages', () => {
  it('needs the app window and its exact origin', () => {
    expect(message({ type: '21id:ready' })).toEqual({ type: 'ready' })
    expect(message({ type: '21id:ready' }, {})).toBeNull()
    expect(message({ type: '21id:ready' }, frame, 'https://demo.21app.uz.evil.example')).toBeNull()
    expect(message({ type: '21id:close' }, frame, 'null')).toBeNull()
    expect(readMessage({ source: null, origin, data: { type: '21id:close' } }, null, origin)).toBeNull()
  })

  it('passes only https links and known types', () => {
    expect(message({ type: '21id:open-link', url: 'https://example.org/a' })).toEqual({ type: 'open-link', url: 'https://example.org/a' })
    for (const url of ['http://example.org', 'javascript:alert(1)', '/relative', 5]) expect(message({ type: '21id:open-link', url })).toBeNull()
    for (const data of [null, 'close', { type: '21id:launch' }]) expect(message(data)).toBeNull()
  })
})

describe('deep links', () => {
  it('keeps /mini/<slug> through sign-in', () => {
    expect(startPath('/mini/room-map', '?tgWebAppStartParam=student_alex', 'student_alex')).toBe('/mini/room-map')
    expect(miniSlug('/mini/Room-Map')).toBe('room-map')
    for (const path of ['/mini', '/mini/', '/mini/a/b', '/mini/..', '/apps/x']) expect(miniSlug(path), path).toBeUndefined()
  })
})

describe('reordering', () => {
  it('swaps neighbours and reports only changed positions', () => {
    const items = [{ id: 'a', position: 0 }, { id: 'b', position: 1 }, { id: 'c', position: 2 }]
    expect(moved(items, 2, -1)).toEqual([{ id: 'c', position: 1 }, { id: 'b', position: 2 }])
    expect(moved(items, 0, -1)).toEqual([])
  })
})
