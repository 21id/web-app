// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { setup, show } from '../../test/harness'
import { AppGlyph, useAppColour } from './glyph'

setup()

const images: { onload: null | (() => void); src: string }[] = []
const icon = (pixels: number[] | null | 'tainted') => {
  images.length = 0
  vi.stubGlobal('Image', class { onload = null; src = ''; constructor() { images.push(this) } })
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation((() => pixels === null ? null : {
    drawImage() {},
    getImageData: () => { if (pixels === 'tainted') throw new Error('tainted'); return { data: new Uint8ClampedArray(pixels) } },
  }) as never)
}

function Tile({ url, slug = 'demo' }: { url: string | null; slug?: string }) {
  const app = { slug, name: ' music', icon_url: url }
  return <AppGlyph app={app} style={useAppColour(app)} />
}
const colour = () => document.querySelector<HTMLElement>('.app-glyph')!.style.getPropertyValue('--app')
const load = () => act(async () => { images.at(-1)?.onload?.() })

describe('the colour of an app tile', () => {
  it('is the average of the colourful pixels, and is kept for the next tile', async () => {
    icon([200, 0, 0, 255, 128, 128, 128, 255, 100, 0, 0, 255])
    await show(<Tile url="/red.png" />)
    await load()
    expect(colour()).toBe('rgb(167 0 0)')
    await show(<Tile key="again" url="/red.png" />)
    expect(colour()).toBe('rgb(167 0 0)')
    expect(images).toHaveLength(1)
  })

  it.each([['/grey.png', [90, 90, 90, 255]], ['/none.png', null], ['/tainted.png', 'tainted' as const]])('keeps a brand tone when %s gives none', async (url, pixels) => {
    icon(pixels)
    await show(<Tile url={url} />)
    await load()
    expect(colour()).toContain('--id21-')
  })

  it('shows the first letter of an app without an icon', async () => {
    await show(<Tile url={null} />)
    expect(document.querySelector('.app-glyph')!.textContent).toBe('M')
    expect(colour()).toContain('--id21-')
  })
})
