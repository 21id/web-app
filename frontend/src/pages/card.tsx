import { useEffect, useState } from 'react'
import { BadgeCheck, CreditCard, Globe2, MapPin, RotateCw } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { api } from '../api'
import type { Save, Student } from '../api'
import { Avatar, Brand, Button, Empty, ErrorMessage, Heading, Panel } from '../components/ui'

function CardFace({ student, back }: { student: Student; back: boolean }) {
  if (!student.card) return null
  const { card } = student
  const publicUrl = `${location.origin}/p/${encodeURIComponent(student.id)}`
  return back ? <div className="student-card card-back">
    <div className="card-back-top"><div><strong>Verify student identity</strong><QRCodeSVG value={publicUrl} size={164} marginSize={3} title="Link to public student profile" /></div>
      <dl className="card-data"><div><dt>Campus</dt><dd>{student.campus || '—'}</dd></div><div><dt>ISIC number</dt><dd>{student.isic || '—'}</dd></div><div><dt>SPIC</dt><dd>{card.spic}</dd></div></dl></div>
    <footer><span>School 21</span><strong>{card.document}</strong></footer>
  </div> : <div className="student-card card-front">
    <header><Brand /><div><strong>School 21 · Intercampus Student Identity Card</strong><span>Межкампусная карта студента</span></div></header>
    <div className="card-front-content"><Avatar url={student.photo_url} nickname={student.nickname} />
      <dl className="card-data">
        <div><dt>Given name</dt><dd>{student.name || '—'}</dd></div><div><dt>Surname</dt><dd>{student.surname || '—'}</dd></div>
        <div><dt>Personal number</dt><dd>{card.student_id}</dd></div><div><dt>Document number</dt><dd>{card.document}</dd></div>
        <div><dt>Nickname</dt><dd>{student.nickname}</dd></div><div><dt>Wave</dt><dd>{student.wave || '—'}</dd></div>
      </dl>
    </div>
    <footer><span>{student.campus}</span>{student.tribe_logo && <img src={student.tribe_logo} alt="Tribe" />}</footer>
  </div>
}

export function CardPage({ student, save, busy }: { student: Student; save: Save; busy: boolean }) {
  const [back, setBack] = useState(false)
  return <><Heading title="Student card" subtitle="Your digital Intercampus Student Identity Card." />
    {student.card ? <div className="card-stage"><CardFace student={student} back={back} /><div className="card-actions"><Button icon={RotateCw} onClick={() => setBack(!back)}>{back ? 'Show front' : 'Show back & QR'}</Button><a className="button secondary" href={`/p/${encodeURIComponent(student.id)}`} target="_blank" rel="noreferrer"><Globe2 size={17} aria-hidden />Public profile</a></div></div>
      : <Panel className="center-panel"><Empty icon={CreditCard} title="Your digital card is ready to issue">Use your card to verify your School 21 student identity.</Empty><Button icon={CreditCard} variant="primary" disabled={busy} onClick={() => { void save('/card', 'POST', {}) }}>{busy ? 'Issuing…' : 'Issue my student card'}</Button></Panel>}
  </>
}

export function PublicProfile({ id }: { id: string }) {
  const [profile, setProfile] = useState<{ nickname: string; campus: string }>()
  const [error, setError] = useState(id ? '' : 'This verification link is invalid.')
  useEffect(() => {
    if (!id) return
    let active = true
    void api<{ nickname: string; campus: string }>(`/p/${encodeURIComponent(id)}`).then(value => {
      if (active) setProfile(value)
    }).catch((error: Error) => {
      if (active) setError(error.message)
    })
    return () => { active = false }
  }, [id])
  return <main className="standalone"><div className="standalone-card"><Brand />
    {profile ? <><Avatar nickname={profile.nickname} /><span className="chip verified"><BadgeCheck size={15} aria-hidden />Verified School 21 student</span><h1>{profile.nickname}</h1>{profile.campus && <p className="icon-text"><MapPin size={17} aria-hidden />{profile.campus}</p>}</> : error ? <><h1>Profile unavailable</h1><ErrorMessage>{error}</ErrorMessage></> : <p role="status">Checking student identity…</p>}
  </div></main>
}
