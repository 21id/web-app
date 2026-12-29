/** What is on the home screen, in which order and size. */
export type Size = 'small' | 'wide' | 'large'
export type WidgetConsentState = 'none' | 'granted' | 'required'
export interface WidgetApp { id: string; name: string; icon_url: string; slug: string }
export interface WidgetCard {
  id: string; key: string; app: WidgetApp; title: string; description: string
  sizes: Size[]; refresh_seconds: number; has_data: boolean; frame_url: string
  /** Page of the app that a click opens, from the reviewed manifest. */
  open?: string | null
  /** Known only for widgets on the screen: the public list has no account. */
  consent?: WidgetConsentState
}
export interface Place { kind: 'builtin' | 'app'; ref: string; size: Size }
export interface Item extends Place { id: string; widget?: WidgetCard; unavailable?: true }

export const limits = { items: 20, widgets: 12 }

export const places = (items: Item[]): Place[] => items.map(({ kind, ref, size }) => ({ kind, ref, size }))
export const same = (one: Item[], other: Item[]) => JSON.stringify(places(one)) === JSON.stringify(places(other))
export const isFull = (items: Item[], kind: Place['kind']) =>
  items.length >= limits.items || (kind === 'app' && items.filter(item => item.kind === 'app').length >= limits.widgets)

export function move(items: Item[], from: number, to: number): Item[] {
  if (from === to || to < 0 || to >= items.length) return items
  const next = [...items]
  next.splice(to, 0, ...next.splice(from, 1))
  return next
}

/** The student's edit on top of a screen that was saved meanwhile. What the server would refuse is left out. */
export function rebase(draft: Item[], fresh: Item[]): Item[] {
  return draft.flatMap(item => {
    const now = fresh.find(other => other.id === item.id)
    if (item.kind === 'builtin') return [item]
    if (!now) return item.unavailable ? [] : [item]
    const size = now.widget && !now.widget.sizes.includes(item.size) ? now.size : item.size
    return [{ ...now, size }]
  })
}
