import { describe, expect, it } from 'vitest'
import { move, places, rebase } from './layout'
import type { Item, WidgetCard } from './layout'

const card = (id: string, title = id): WidgetCard => ({ id, key: id, app: { id: 'a', name: 'App', slug: 'app', icon_url: '' }, title, description: '', sizes: ['small', 'wide'], refresh_seconds: 0, has_data: true, frame_url: 'https://app.21app.uz/' })
const builtin = (ref: string): Item => ({ id: 'builtin:' + ref, kind: 'builtin', ref, size: 'wide' })
const app = (ref: string, extra: Partial<Item> = {}): Item => ({ id: 'app:' + ref, kind: 'app', ref, size: 'small', widget: card(ref), ...extra } as Item)
const refs = (items: Item[]) => items.map(item => item.ref)

describe('layout', () => {
  it('moves within the list and never out of it', () => {
    const items = ['card', 'quick', 'todo'].map(builtin)
    expect(refs(move(items, 0, 2))).toEqual(['quick', 'todo', 'card'])
    expect(refs(move(items, 2, 0))).toEqual(['todo', 'card', 'quick'])
    expect(move(items, 0, -1)).toBe(items)
    expect(move(items, 2, 3)).toBe(items)
  })

  it('sends only what the server stores', () => {
    expect(places([app('w1')])).toEqual([{ kind: 'app', ref: 'w1', size: 'small' }])
  })

  it('puts the edit on top of a newer screen: order, sizes and additions stay', () => {
    const draft = [app('w1', { size: 'wide' }), builtin('card'), app('w2')]
    const fresh = [builtin('card'), builtin('quick'), app('w1', { widget: card('w1', 'New title') })]
    const next = rebase(draft, fresh)
    expect(refs(next)).toEqual(['w1', 'card', 'w2'])
    expect(next[0]).toMatchObject({ size: 'wide', widget: { title: 'New title' } })
  })

  it('drops what the server would refuse: an unavailable widget that the newer screen no longer has', () => {
    const gone = { widget: undefined, unavailable: true as const }
    expect(refs(rebase([app('w1', gone), app('w2', gone)], [app('w2', gone)]))).toEqual(['w2'])
  })

  it('uses a size the newer version of a widget still has', () => {
    const fresh = [app('w1', { widget: { ...card('w1'), sizes: ['wide'] }, size: 'wide' })]
    expect(rebase([app('w1')], fresh)[0].size).toBe('wide')
  })
})
