import { useT } from '../i18n'
import { formatDate } from '../pages/developer-ui'

const nextSteps: Record<string, string> = {
  draft: 'Next: send it for review when it is ready.',
  pending: 'Next: wait. An administrator will read it and decide.',
  approved: 'Nothing to do: it works for everyone.',
  rejected: 'Next: fix what the reason says and send it again.',
  revoked: 'Next: send a corrected one. This one can no longer be used.',
  suspended: 'Next: fix what the reason says, then contact an administrator.',
}

/** Russian dates end in "г.", which would double the full stop of the sentence. */
const dated = (sentence: string) => sentence.replace(/\.\.$/, '.')

/** For developers: when something was sent and decided, and what to do now. Who decided is never shown. */
export function ReviewState({ status, submitted, reviewed }: { status: string; submitted?: string | null; reviewed?: string | null }) {
  const t = useT()
  const parts = [
    submitted && dated(t('Sent for review {date}.', { date: formatDate(submitted) })),
    reviewed && status !== 'pending' && status !== 'draft' && dated(t('Decided {date}.', { date: formatDate(reviewed) })),
    nextSteps[status] && t(nextSteps[status]),
  ].filter(Boolean)
  return parts.length ? <p className="muted">{parts.join(' ')}</p> : null
}
