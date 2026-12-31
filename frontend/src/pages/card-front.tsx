import { lazy } from 'react'
import type { Student } from '../api'
import { useT } from '../i18n'
import './card.css'

export const missing = '—'
export type IssuedCard = NonNullable<Student['card']>
export type PrintedStudent = Pick<Student, 'name' | 'surname' | 'school_name' | 'school_surname' | 'nickname' | 'photo_url' | 'wave' | 'tribe_logo' | 'tribe_name'>

export const CardArtwork = lazy(async () => {
  const [front, back] = await Promise.all([
    import('../assets/isic-front.svg?raw'),
    import('../assets/isic-back.svg?raw'),
  ])
  const layers = [front.default, back.default].map(svg => svg.slice(svg.indexOf('>') + 1, svg.lastIndexOf('</svg>')))
  // These are local vector layers. React renders all student data separately.
  return { default: ({ side }: { side: 'front' | 'back' }) => <g dangerouslySetInnerHTML={{ __html: layers[side === 'front' ? 0 : 1] }} /> }
})

export function CardValue({ x, y, width, value }: { x: number; y: number; width: number; value?: string }) {
  const text = value || missing
  // Original SF Mono outlines advance 185.45 units at 300px.
  const length = Math.min(width, Array.from(text).length * 185.45)
  const fontSize = 300 * length / (Array.from(text).length * 185.45)
  return <text className="id-card-value" x={x} y={y} fontSize={fontSize} textLength={length} lengthAdjust="spacingAndGlyphs">{text}</text>
}

export function CardPortrait({ id, student, initials = true }: { id: string; student: Pick<Student, 'nickname' | 'photo_url'>; initials?: boolean }) {
  return <svg id={id} width="600" height="900" viewBox="0 0 600 900" overflow="hidden">
    <rect width="600" height="900" fill="var(--id21-accent-soft)" />
    {initials && <text x="300" y="495" textAnchor="middle" fontSize="180" fontWeight="750" fill="var(--id21-accent-text)">{student.nickname.slice(0, 2).toUpperCase()}</text>}
    {student.photo_url && <image href={student.photo_url} width="600" height="900" preserveAspectRatio="xMidYMid slice" />}
  </svg>
}

/** The Latin and the Cyrillic spelling of a name, from the profile and School 21. */
function spellings(own = '', school = '') {
  const cyrillic = /\p{Script=Cyrillic}/u
  const all = [own.trim(), school.trim()].filter(Boolean)
  const latin = all.find(value => !cyrillic.test(value)) ?? ''
  const other = all.find(value => cyrillic.test(value)) ?? ''
  return { latin, printed: [latin, other].filter(Boolean).join('/').toUpperCase() }
}

export const cardNames = (student: PrintedStudent) => ({
  name: spellings(student.name, student.school_name),
  surname: spellings(student.surname, student.school_surname),
})

/** Twelve hex digits that change with the card, printed on both sides as on the template. */
export function cardCode(card: Pick<IssuedCard, 'student_id' | 'document'>) {
  return [0x811c9dc5, 0x01000193].map(seed => {
    let hash = seed
    for (const char of card.document + card.student_id) hash = Math.imul(hash ^ char.charCodeAt(0), 0x01000193)
    return (hash >>> 8).toString(16).padStart(6, '0')
  })
}

/** A card without a number yet is drawn with dashes and without its code. */
export function CardFront({ student, card, active = true }: { student: PrintedStudent; card: Pick<IssuedCard, 'student_id' | 'document'>; active?: boolean }) {
  const t = useT()
  const { name, surname } = cardNames(student)
  const code = card.document && card.student_id ? cardCode(card) : undefined
  return <div className="id-card-face id-card-front" aria-hidden={!active}>
    <svg className="id-card-artwork" viewBox="0 0 8560 5398" fill="none" role="img" aria-label={t('Front of School 21 student card')}>
      <desc>{`Given name ${name.printed || missing}. Surname ${surname.printed || missing}. Personal number ${card.student_id || missing}. Document number ${card.document || missing}. Nickname ${student.nickname}. Wave ${student.wave || missing}. Tribe ${student.tribe_name || missing}.`}</desc>
      <defs>
        <CardPortrait id="image1_368_2645" student={student} initials={false} />
        {student.tribe_logo && <image id="image0_368_2645" href={student.tribe_logo} width="640" height="640" />}
      </defs>
      <CardArtwork side="front" />
      {/* Drawn in card units: inside the portrait's pattern the text is too small for Chrome to centre. */}
      {!student.photo_url && <text x="1711" y="3360" textAnchor="middle" fontSize="880" fontWeight="750" fill="var(--id21-accent-text)">{student.nickname.slice(0, 2).toUpperCase()}</text>}
      <CardValue x={3490} y={1600} width={4200} value={name.printed} />
      <CardValue x={3490} y={2290} width={4200} value={surname.printed} />
      <CardValue x={3490} y={3626} width={2460} value={card.student_id} />
      <CardValue x={6065} y={3626} width={2295} value={student.wave} />
      <CardValue x={3490} y={4317} width={2460} value={card.document} />
      <CardValue x={3490} y={5008} width={2460} value={student.nickname} />
      <CardValue x={6065} y={5008} width={1680} value={student.tribe_name?.toUpperCase()} />
      {code && <text className="id-card-code" x="240" y="5130" fontSize="170" textLength="2940" lengthAdjust="spacing">{[...code.join(' ')].join(' ')}</text>}
    </svg>
  </div>
}
