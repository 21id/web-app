import { api, RequestError } from '../api'
import type { MiniScope } from '../mini/api'
import { consentScopes, launchMiniApp, listMiniApps } from '../mini/api'
import type { Answer } from './feed'
import { isFull, places } from './layout'
import type { Item, Place, WidgetCard } from './layout'

export interface Screen { revision: number; items: Item[] }
export interface MarketWidget extends WidgetCard { scopes: MiniScope[]; demo: unknown }
export interface ManagedWidget extends WidgetCard {
  scopes: string[]; demo: unknown; status: 'draft' | 'pending' | 'approved' | 'rejected'; review_reason: string
  submitted_at?: string | null; reviewed_at?: string | null
  live: boolean; hidden: boolean; hidden_reason: string; retired: boolean; deployment: number; revision: string
}

const screenPath = (lang: string) => `/me/dashboard?lang=${lang}`
export const readScreen = (lang: string, account: string) => api<Screen>(screenPath(lang), 'GET', undefined, account)
export const saveScreen = (revision: number, items: Item[], lang: string, account: string) =>
  api<Screen>(screenPath(lang), 'PUT', { revision, items: places(items) }, account)
export const resetScreen = (lang: string, account: string) => api<Screen>(screenPath(lang), 'DELETE', undefined, account)

export const listWidgets = (lang: string) => api<{ items: MarketWidget[] }>(`/public/widgets?lang=${lang}`).then(result => result.items)
export const widgetData = (id: string, refresh: boolean, lang: string, account: string) =>
  api<Answer>(`/widgets/${encodeURIComponent(id)}/data?lang=${lang}`, 'POST', { refresh }, account)

export const isStale = (error: unknown) => error instanceof RequestError && error.code === 'stale_revision'

/** A small change that is safe to repeat on a newer screen. */
export async function changeScreen(change: (items: Item[]) => Item[], lang: string, account: string): Promise<Screen> {
  for (let attempt = 1; ; attempt += 1) {
    const { revision, items } = await readScreen(lang, account)
    const next = change(items)
    if (next === items) return { revision, items }
    try {
      return await saveScreen(revision, next, lang, account)
    } catch (error) {
      if (!isStale(error) || attempt === 3) throw error
    }
  }
}

export const fullScreen = 'Your home screen is full. Remove something first.'
export const addWidget = (widget: WidgetCard, lang: string, account: string) => changeScreen(items => {
  const place: Place = { kind: 'app', ref: widget.id, size: widget.sizes[0] }
  const id = 'app:' + widget.id
  if (items.some(item => item.id === id)) return items
  if (isFull(items, 'app')) throw new Error(fullScreen)
  return [...items, { id, ...place, widget }]
}, lang, account)

/** Permissions the student has to answer before this widget is added; the app itself is asked, never the widget's data. */
export async function scopesToAsk(widget: WidgetCard, lang: string, account: string): Promise<MiniScope[] | undefined> {
  if (!widget.has_data) return undefined
  const app = (await listMiniApps(lang, account)).find(item => item.id === widget.app.id)
  if (app?.consent !== 'required') return undefined
  try {
    await launchMiniApp(widget.app.id, lang, account)
    return undefined
  } catch (error) {
    const scopes = consentScopes(error)
    if (!scopes) throw error
    return scopes
  }
}
