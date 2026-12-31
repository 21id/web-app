import './communities-hub.css'

/** The same colour for every community of one category. */
function tone(text: string) {
  let value = 0
  for (const char of text) value = (value * 31 + char.codePointAt(0)!) >>> 0
  return value % 5
}

export function initials(title: string) {
  const words = title.match(/[\p{L}\p{N}]+/gu) ?? []
  return words.slice(0, 2).map(word => [...word][0]).join('').toUpperCase() || '#'
}

export function CommunityLogo({ title, url, category }: { title: string; url?: string | null; category?: string | null }) {
  return <span className="community-logo" data-tone={url ? undefined : tone(category || title)} aria-hidden>
    {url ? <img src={url} alt="" loading="lazy" /> : initials(title)}
  </span>
}
