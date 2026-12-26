import campuses from '../assets/campuses/campuses.json'

const images = import.meta.glob<string>('../assets/campuses/*.webp', { eager: true, query: '?url', import: 'default' })

const names = new Map<string, string>()
for (const row of campuses) for (const name of [row.slug, row.code, row.school21_name]) if (name) names.set(name.toLowerCase(), row.emblem ?? '')
// Then bare city names; the first row of a city is its own campus.
for (const row of campuses) for (const name of Object.values(row.city)) if (!names.has(name.toLowerCase())) names.set(name.toLowerCase(), row.emblem ?? '')

/** The city emblem behind a stored campus name, or an initials tile. */
export function CampusEmblem({ campus, size = 24 }: { campus: string; size?: number }) {
  const file = names.get(campus.toLowerCase().replace(/^21 /, '')) ?? names.get(campus.toLowerCase())
  const url = file ? images[`../assets/campuses/${file}`] : undefined
  return url
    ? <img className="campus-emblem" src={url} alt="" width={size} height={size} loading="lazy" />
    : <span className="campus-emblem initials" style={{ width: size, height: size }} aria-hidden>{campus.slice(0, 2).toUpperCase() || '—'}</span>
}
