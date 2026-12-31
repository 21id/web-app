// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'
import { calls, find, fire, page, routes, setup, show, shows } from '../../test/harness'
import { rowsCatalog } from '../locale-rows'
import { LiveWidget } from './live-widget'
import { WidgetPreview } from './preview'

setup()

const text = 'This browser can’t show widgets yet. Try the latest Chrome, Edge, Firefox or Safari.'
const widget = { id: 'w1', key: 'pulse', app: { id: 'a1', name: 'Pulse', icon_url: '', slug: 'pulse' }, title: 'Campus pulse', description: '', sizes: ['small' as const], refresh_seconds: 120, has_data: true, frame_url: 'https://pulse.21app.uz/_21id/widget/1/pulse', consent: 'none' as const }
const say = (source: Window) => fire(window, new MessageEvent('message', { data: { type: '21id:widget-unsupported' }, origin: 'null', source }))
const frame = () => document.querySelector('iframe')

describe('a browser that cannot run widgets', () => {
  it('says so at once on the home screen, asks for no data', async () => {
    routes['POST /widgets/w1/data'] = { data: 1, at: new Date().toISOString() }
    await show(<LiveWidget widget={widget} size="small" account="me" student={{ nickname: 'neo' }} remove={vi.fn()} />)
    await say(window)
    expect(frame()).not.toBeNull()
    await say(frame()!.contentWindow!)
    await shows(text)
    expect(frame()).toBeNull()
    expect(find('Try again')).toBeUndefined()
    expect(find('Refresh Campus pulse')).toBeUndefined()
    expect(calls).toHaveLength(0)
  })

  it('says the same in a preview, without a retry', async () => {
    await show(<WidgetPreview widget={widget} demo={{}} />)
    await say(frame()!.contentWindow!)
    expect(page()).toContain(text)
    expect(find('Try again')).toBeUndefined()
  })
})

describe('the new Uzbek alphabet', () => {
  it('leaves the browser name as it is', () => {
    const [spelled] = Object.values(rowsCatalog([['a', 'b', 'Chrome uchun', 'c']]).uz_new)
    expect(spelled).toBe('Chrome uçun')
  })
})
