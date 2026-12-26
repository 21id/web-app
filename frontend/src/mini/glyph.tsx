import { useEffect, useState } from 'react'
import type { CSSProperties } from 'react'

const colours = new Map<string, string>()
// Apps without a coloured icon take brand blues and neutrals; the pattern tells them apart.
const tones = [
  'var(--id21-blue)',
  'color-mix(in srgb, var(--id21-blue) 60%, black)',
  'color-mix(in srgb, var(--id21-blue) 45%, var(--id21-muted))',
  'color-mix(in srgb, var(--id21-muted) 80%, black)',
]

function hash(text: string) {
  let value = 0
  for (const char of text) value = (value * 31 + char.codePointAt(0)!) >>> 0
  return value
}

/** The average of the icon's colourful pixels, so its tile and card take after it. */
function sample(image: HTMLImageElement): string | undefined {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 16
  const context = canvas.getContext('2d')
  if (!context) return undefined
  context.drawImage(image, 0, 0, 16, 16)
  const { data } = context.getImageData(0, 0, 16, 16)
  let red = 0, green = 0, blue = 0, total = 0
  for (let at = 0; at < data.length; at += 4) {
    const [r, g, b, a] = data.subarray(at, at + 4)
    const weight = (Math.max(r, g, b) - Math.min(r, g, b)) * (a / 255)
    red += r * weight; green += g * weight; blue += b * weight; total += weight
  }
  return total ? `rgb(${[red, green, blue].map(channel => Math.round(channel / total)).join(' ')})` : undefined
}

export interface Glyph { slug: string; name: string; icon_url?: string | null }

/** `--app` for a card or tile: from the icon once it loads, otherwise from the app's short name. */
export function useAppColour({ slug, icon_url }: Glyph) {
  const [picked, setPicked] = useState(() => icon_url ? colours.get(icon_url) : undefined)
  useEffect(() => {
    if (!icon_url || colours.has(icon_url)) return
    const image = new Image()
    image.onload = () => {
      try {
        const colour = sample(image)
        if (!colour) return
        colours.set(icon_url, colour)
        setPicked(colour)
      } catch {
        // A tainted or unreadable image keeps the generated colour.
      }
    }
    image.src = icon_url
    return () => { image.onload = null }
  }, [icon_url])
  const seed = hash(slug)
  return { '--app': picked ?? tones[seed % tones.length], '--app-turn': `${seed % 180}deg` } as CSSProperties
}

export function AppGlyph({ app, style }: { app: Glyph; style?: CSSProperties }) {
  return <span className="app-glyph" data-pattern={app.icon_url ? undefined : hash(app.slug) % 3} style={style} aria-hidden>
    {app.icon_url ? <img src={app.icon_url} alt="" /> : <span>{[...app.name.trim()][0]?.toUpperCase()}</span>}
  </span>
}
