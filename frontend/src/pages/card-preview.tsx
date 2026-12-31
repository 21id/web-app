import { Suspense } from 'react'
import type { Student } from '../api'
import type { CardOrder } from '../card-orders'
import { useT } from '../i18n'
import { CardFront } from './card-front'

type Details = Pick<NonNullable<CardOrder['card']>, 'name' | 'surname' | 'nickname' | 'photo_url'>

/** The front of the card with exactly the name, surname and photo that are sent to print. */
export function PrintPreview({ student, details, number = student.card?.student_id, document }: { student: Student; details: Details; number?: string | null; document?: string | null }) {
  const t = useT()
  return <div className="print-card">
    <Suspense fallback={<p role="status">{t('Loading card artwork…')}</p>}>
      <CardFront card={{ student_id: number ?? '', document: document ?? '' }} student={{
        name: details.name, surname: details.surname, nickname: details.nickname, photo_url: details.photo_url ?? '',
        wave: student.wave, tribe_logo: student.tribe_logo, tribe_name: student.tribe_name,
      }} />
    </Suspense>
  </div>
}
