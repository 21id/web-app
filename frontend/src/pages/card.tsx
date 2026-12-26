import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { ExternalLink, Globe2, Info, RotateCw } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { api } from '../api'
import type { Student } from '../api'
import { VerificationCode } from './verify'
import { Button, Dialog, Heading, Panel } from '../components/ui'
import { publicProfileUrl } from './public-profile'
import { PhysicalIssuance } from './issuance'
import { useT } from '../i18n'
import './card.css'

const missing = '—'
type Tab = 'digital' | 'physical'
const tabs: { id: Tab }[] = [{ id: 'digital' }, { id: 'physical' }]
const tabLabels: Record<Tab, string> = { digital: 'Digital', physical: 'Physical' }
const initialTab = (): Tab => window.location.pathname.replace(/\/$/, '') === '/physical' || new URLSearchParams(window.location.search).get('tab') === 'physical' ? 'physical' : 'digital'
const CardArtwork = lazy(async () => {
  const [front, back] = await Promise.all([
    import('../assets/isic-front.svg?raw'),
    import('../assets/isic-back.svg?raw'),
  ])
  const layers = [front.default, back.default].map(svg => svg.slice(svg.indexOf('>') + 1, svg.lastIndexOf('</svg>')))
  // These are local vector layers. React renders all student data separately.
  return { default: ({ side }: { side: 'front' | 'back' }) => <g dangerouslySetInnerHTML={{ __html: layers[side === 'front' ? 0 : 1] }} /> }
})

type IssuedCard = NonNullable<Student['card']>

/** Issues the card (idempotent). Returns '' once it exists, otherwise why it could not be issued. */
export async function issueCard(account: string, reload: () => Promise<void>): Promise<string> {
  try {
    const { card_error } = await api<{ card_error: string | null }>('/onboarding/complete', 'POST', undefined, account)
    if (card_error) return card_error
    await reload()
    return ''
  } catch {
    return 'failed'
  }
}

export function useCardIssue(student: Student, reload: () => Promise<void>) {
  const [error, setError] = useState('')
  const missingCard = !student.card
  const issue = useCallback(() => {
    setError('')
    void issueCard(student.id, reload).then(setError)
  }, [student.id, reload])
  useEffect(() => { if (missingCard) issue() }, [missingCard, issue])
  return { error, retry: issue }
}

const issueErrors: Record<string, string> = {
  card_not_configured: 'Your campus or wave is not set up for cards yet. An admin has to add it. You can ask through Help in the bot.',
  card_numbers_exhausted: 'There are no card numbers left for your wave. Please ask an admin through Help in the bot.',
}

export function CardIssueState({ error, retry }: { error: string; retry: () => void }) {
  const t = useT()
  if (!error) return <p role="status" className="muted">{t('Issuing your card…')}</p>
  return <>
    <p className="notice" role="alert">{t(issueErrors[error] ?? 'We could not issue your card. Please try again.')}</p>
    <Button icon={RotateCw} onClick={retry}>{t('Try again')}</Button>
  </>
}

function CardValue({ x, y, width, value }: { x: number; y: number; width: number; value?: string }) {
  const text = value || missing
  // Original SF Mono outlines advance 185.45 units at 300px.
  const length = Math.min(width, Array.from(text).length * 185.45)
  const fontSize = 300 * length / (Array.from(text).length * 185.45)
  return <text className="id-card-value" x={x} y={y} fontSize={fontSize} textLength={length} lengthAdjust="spacingAndGlyphs">{text}</text>
}

function CardPortrait({ id, student }: { id: string; student: Student }) {
  return <svg id={id} width="600" height="900" viewBox="0 0 600 900" overflow="hidden">
    <rect width="600" height="900" fill="#e8f3ed" />
    <text x="300" y="495" textAnchor="middle" fontSize="180" fontWeight="750" fill="#2f6f50">{student.nickname.slice(0, 2).toUpperCase()}</text>
    {student.photo_url && <image href={student.photo_url} width="600" height="900" preserveAspectRatio="xMidYMid slice" />}
  </svg>
}

// Code 128 symbol widths for pairs of digits, the checksum, Start C and Stop.
const barcodePatterns = `
  212222 222122 222221 121223 121322 131222 122213 122312 132212 221213
  221312 231212 112232 122132 122231 113222 123122 123221 223211 221132
  221231 213212 223112 312131 311222 321122 321221 312212 322112 322211
  212123 212321 232121 111323 131123 131321 112313 132113 132311 211313
  231113 231311 112133 112331 132131 113123 113321 133121 313121 211331
  231131 213113 213311 213131 311123 311321 331121 312113 312311 332111
  314111 221411 431111 111224 111422 121124 121421 141122 141221 112214
  112412 122114 122411 142112 142211 241211 221114 413111 241112 134111
  111242 121142 121241 114212 124112 124211 411212 421112 421211 212141
  214121 412121 111143 111341 131141 114113 114311 411113 411311 113141
  114131 311141 411131 211412 211214 211232 2331112
`.trim().split(/\s+/)

function PersonalNumberBarcode({ number }: { number: string }) {
  const digits = number.replaceAll(' ', '')
  if (!/^\d{8}$/.test(digits)) return null

  const pairs = Array.from({ length: 4 }, (_, index) => Number(digits.slice(index * 2, index * 2 + 2)))
  const checksum = pairs.reduce((sum, pair, index) => sum + pair * (index + 1), 105) % 103
  const widths = [105, ...pairs, checksum, 106].map(code => barcodePatterns[code]).join('')
  let x = 10
  let bars = ''
  Array.from(widths, digit => Number(digit)).forEach((width, index) => {
    if (index % 2 === 0) bars += `M${x} 0h${width}v50h-${width}z`
    x += width
  })

  return <svg x="4651" y="312" width="1321" height="409" viewBox={`0 0 ${x + 10} 50`} preserveAspectRatio="none">
    <rect width={x + 10} height="50" fill="white" />
    <path d={bars} fill="black" shapeRendering="crispEdges" />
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

const cardNames = (student: Student) => ({
  name: spellings(student.name, student.school_name),
  surname: spellings(student.surname, student.school_surname),
})

/** Twelve hex digits that change with the card, printed on both sides as on the template. */
function cardCode(card: IssuedCard) {
  return [0x811c9dc5, 0x01000193].map(seed => {
    let hash = seed
    for (const char of card.document + card.student_id) hash = Math.imul(hash ^ char.charCodeAt(0), 0x01000193)
    return (hash >>> 8).toString(16).padStart(6, '0')
  })
}

export function machineReadableLines(student: Student, card: IssuedCard) {
  const encode = (value: string) => value.normalize('NFD').replace(/\p{Mark}/gu, '').toUpperCase().replace(/[^A-Z0-9-]+/g, '<')
  const document = encode(card.document.replaceAll(' ', ''))
  const number = encode(card.student_id.replaceAll(' ', ''))
  const { name, surname } = cardNames(student)
  const pad = (line: string, length = 30) => line.slice(0, length).padEnd(length, '<')
  return [
    pad(`I<S21<${document}<${number}`),
    `${pad(`${document.slice(1, 4)}<${encode(student.nickname)}`, 29)}X`,
    pad(`${encode(surname.latin)}<${encode(name.latin)}`),
  ]
}

function CardFront({ student, card, active }: { student: Student; card: IssuedCard; active: boolean }) {
  const t = useT()
  const { name, surname } = cardNames(student)
  const code = cardCode(card)
  return <div className="id-card-face id-card-front" aria-hidden={!active}>
    <svg className="id-card-artwork" viewBox="0 0 8560 5398" fill="none" role="img" aria-label={t('Front of School 21 student card')}>
      <desc>{`Given name ${name.printed || missing}. Surname ${surname.printed || missing}. Personal number ${card.student_id}. Document number ${card.document}. Nickname ${student.nickname}. Wave ${student.wave || missing}. Tribe ${student.tribe_name || missing}.`}</desc>
      <defs>
        <CardPortrait id="image1_368_2645" student={student} />
        {student.tribe_logo && <image id="image0_368_2645" href={student.tribe_logo} width="640" height="640" />}
      </defs>
      <CardArtwork side="front" />
      <CardValue x={3490} y={1600} width={4200} value={name.printed} />
      <CardValue x={3490} y={2290} width={4200} value={surname.printed} />
      <CardValue x={3490} y={3626} width={2460} value={card.student_id} />
      <CardValue x={6065} y={3626} width={2295} value={student.wave} />
      <CardValue x={3490} y={4317} width={2460} value={card.document} />
      <CardValue x={3490} y={5008} width={2460} value={student.nickname} />
      <CardValue x={6065} y={5008} width={1680} value={student.tribe_name?.toUpperCase()} />
      <text className="id-card-code" x="240" y="5130" fontSize="170" textLength="2940" lengthAdjust="spacing">{[...code.join(' ')].join(' ')}</text>
    </svg>
  </div>
}

function CardBack({ student, card, active }: { student: Student; card: IssuedCard; active: boolean }) {
  const t = useT()
  const publicUrl = publicProfileUrl(student.nickname)
  const issuedDate = card.issued_at?.match(/^(\d{4})-(\d{2})-(\d{2})/)
  const issueDate = issuedDate ? `${issuedDate[3]} ${issuedDate[2]} ${issuedDate[1]}` : undefined
  const code = cardCode(card)

  return <div className="id-card-face id-card-back" aria-hidden={!active}>
    <svg className="id-card-artwork" viewBox="0 0 8560 5398" fill="none" role="img" aria-label={t('Back of School 21 student card')}>
      <desc>{`Personal number ${card.student_id}. Nickname ${student.nickname}. SPIC ${card.spic}. Issue date ${issueDate || missing}. ISIC number ${student.isic || missing}. QR code links to the public student profile.`}</desc>
      <defs>
        <CardPortrait id="image0_368_2648" student={student} />
        {student.tribe_logo && <image id="image1_368_2648" href={student.tribe_logo} width="640" height="640" style={{ filter: 'brightness(0) saturate(100%) invert(26%) sepia(23%) saturate(1055%) hue-rotate(56deg)' }} />}
      </defs>
      <CardArtwork side="back" />
      <QRCodeSVG value={publicUrl} x={200} y={1276} size={1772} marginSize={0} bgColor="transparent" level="M" title={t('Link to public student profile')} />
      <PersonalNumberBarcode number={card.student_id} />
      <CardValue x={2615} y={623} width={1980} value={card.student_id} />
      <CardValue x={2375} y={1690} width={2210} value={student.nickname} />
      <CardValue x={2375} y={2761} width={2210} value={card.spic} />
      <CardValue x={4657} y={1688} width={3150} value={issueDate} />
      <CardValue x={4657} y={2391} width={3100} value={student.isic} />
      {code.map((part, index) => <text className="id-card-code" key={index} x="7185" y={1205 + 195 * index} fontSize="170">{part}</text>)}
      {machineReadableLines(student, card).map((line, index) =>
        <text className="id-card-machine-text" key={index} x="310" y={3818.28 + 580 * index} textLength="7948.1" lengthAdjust="spacing">{line}</text>,
      )}
    </svg>
  </div>
}

export function CardPage({ student, reload }: { student: Student; reload: () => Promise<void> }) {
  const t = useT()
  const [tab, setTab] = useState<Tab>(initialTab)
  const issue = useCardIssue(student, reload)
  const [expanded, setExpanded] = useState(false)
  const [shareOpen, setShareOpen] = useState(false)
  const [verificationInfo, setVerificationInfo] = useState(false)
  const publicUrl = publicProfileUrl(student.nickname)
  const [tilt, setTilt] = useState(0)
  const [turn, setTurn] = useState(0)
  const [dragAngle, setDragAngle] = useState<number>()
  const drag = useRef<{ x: number; y: number; pointer: number; moved: boolean }>(null)
  const suppressClick = useRef(false)
  const back = Math.abs(turn % 2) === 1
  const angle = turn * 180 + (dragAngle ?? 0)
  function flip() {
    setTurn(previous => previous + 1)
  }
  const viewport = student.card && <div className="id-card-viewport" id="student-card">
        <Suspense fallback={<p role="status">{t('Loading card artwork…')}</p>}>
          <div className={`id-card-rotor${back ? ' is-flipped' : ''}${dragAngle === undefined ? '' : ' is-dragging'}`} style={{ transform: `rotateX(${tilt}deg) rotateY(${angle}deg)` }}>
            <CardFront student={student} card={student.card} active={!back} />
            <CardBack student={student} card={student.card} active={back} />
          </div>
        </Suspense>
        <button className="id-card-flip" type="button" aria-label={!expanded ? t('Inspect card in 3D') : back ? t('Flip card to the front') : t('Flip card to the back')}
          onPointerDown={event => {
            if (!event.isPrimary || event.button !== 0) return
            suppressClick.current = false
            drag.current = { x: event.clientX, y: event.clientY, pointer: event.pointerId, moved: false }
            event.currentTarget.setPointerCapture(event.pointerId)
          }}
          onPointerMove={event => {
            const start = drag.current
            if (!start || event.pointerId !== start.pointer) return
            const delta = event.clientX - start.x
            const dy = expanded ? event.clientY - start.y : 0
            if (!start.moved && Math.hypot(delta, dy) < 7) return
            start.moved = true
            setTilt(Math.max(-48, Math.min(48, -dy / event.currentTarget.clientHeight * 100)))
            const rotation = delta / event.currentTarget.clientWidth * 300
            setDragAngle(Math.max(-175, Math.min(175, rotation)))
          }}
          onPointerUp={event => {
            const start = drag.current
            if (!start || start.pointer !== event.pointerId) return
            drag.current = null
            suppressClick.current = start.moved
            const delta = event.clientX - start.x
            if (start.moved && Math.abs(delta) > 32) setTurn(previous => previous + Math.sign(delta))
            setTilt(0)
            setDragAngle(undefined)
          }}
          onLostPointerCapture={() => {
            drag.current = null
            setTilt(0)
            setDragAngle(undefined)
          }}
          onClick={() => {
            if (!suppressClick.current) {
              if (expanded) flip()
              else setExpanded(true)
            }
            suppressClick.current = false
          }} />
      </div>
  const digital = <>
    {student.card ? <div className="id-card-stage">
      {expanded ? <Dialog title={t('Student card')} className="card-inspector" close={() => { setExpanded(false); setTilt(0); setDragAngle(undefined) }}>
        {viewport}
        <footer><p>{t('Drag to rotate or tap to flip.')}</p><Button icon={RotateCw} onClick={flip}>{back ? t('Show front') : t('Show back')}</Button></footer>
      </Dialog> : viewport}
      {!student.photo_url && <p className="muted">{t('Your card shows your initials until you add a photo.')} <a href="/profile">{t('Add a photo')}</a></p>}
      <div className="id-card-actions">
        <Button icon={RotateCw} variant="primary" aria-controls="student-card" onClick={flip}>{back ? t('Show front') : t('Show back & QR')}</Button>
        <Button icon={Globe2} onClick={() => setShareOpen(true)}>{t('Public profile')}</Button>
      </div>
      {shareOpen && <Dialog title={t('Share public profile')} className="public-qr-dialog" close={() => setShareOpen(false)}>
        <div className="public-share-qr">
          <QRCodeSVG value={publicUrl} size={248} marginSize={4} level="H" title={t('Public profile QR for {name}', { name: student.nickname })}
            imageSettings={student.photo_url ? { src: student.photo_url, width: 44, height: 44, excavate: true } : undefined} />
        </div>
        <a href={publicUrl} className="button primary" target="_blank" rel="noopener noreferrer"><ExternalLink size={17} aria-hidden />{t('Open in a new tab')}</a>
      </Dialog>}
      <Panel className="verification-panel" title={t('Single-use verification')} action={<button className="icon-button" type="button" aria-label={t('About single-use verification')} onClick={() => setVerificationInfo(true)}><Info size={22} aria-hidden /></button>}>
        <VerificationCode account={student.id} />
        {verificationInfo && <Dialog title={t('Single-use verification')} close={() => setVerificationInfo(false)}>
          <p>{t('Show this code when someone needs to verify your student card. The code can be used once and expires after 60 seconds.')}</p>
        </Dialog>}
      </Panel>
    </div> : <Panel className="center-panel"><CardIssueState {...issue} /></Panel>}
  </>
  const select = (next: Tab) => {
    setTab(next)
    const url = new URL(window.location.href)
    url.pathname = '/card'
    url.searchParams.delete('series')
    if (next === 'physical') url.searchParams.set('tab', 'physical'); else url.searchParams.delete('tab')
    window.history.replaceState(null, '', url)
  }
  const move = (event: KeyboardEvent<HTMLButtonElement>) => {
    const next = tabs.findIndex(item => item.id === tab) + (event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0)
    if (!['ArrowRight', 'ArrowLeft'].includes(event.key)) return
    event.preventDefault()
    const target = tabs[(next + tabs.length) % tabs.length].id
    select(target)
    document.getElementById('card-tab-' + target)?.focus()
  }
  return <><Heading title={t('Student card')} subtitle={tab === 'physical' ? t('Order your 21ID physical card.') : t('Your 21ID Digital student card.')} />
    <div className="card-tabs" role="tablist" aria-label={t('Card type')}>
      {tabs.map(item => <button key={item.id} id={'card-tab-' + item.id} type="button" role="tab" aria-selected={tab === item.id} aria-controls={'card-panel-' + item.id} tabIndex={tab === item.id ? 0 : -1} onClick={() => select(item.id)} onKeyDown={move}>{t(tabLabels[item.id])}</button>)}
    </div>
    <div id={'card-panel-' + tab} role="tabpanel" aria-labelledby={'card-tab-' + tab}>
      {tab === 'physical' ? <PhysicalIssuance key={student.id} account={student.id} embedded /> : digital}
    </div>
  </>
}
