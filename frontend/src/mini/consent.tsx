import { ShieldCheck } from 'lucide-react'
import { Button, ErrorMessage } from '../components/ui'
import { useT } from '../i18n'
import type { MiniScope } from './api'

/** Lists exactly what the app asks for; nothing is granted until the student presses Allow. */
export function Consent({ name, scopes, busy, error, agree, cancel }: {
  name: string; scopes: MiniScope[]; busy: boolean; error: string; agree: () => void; cancel: () => void
}) {
  const t = useT()
  return <section className="mini-consent" aria-labelledby="mini-consent-title">
    <div className="tile-icon"><ShieldCheck size={22} aria-hidden /></div>
    <h2 id="mini-consent-title">{t('{name} asks for access', { name })}</h2>
    <p className="muted">{t('You can remove this access later under Connected apps.')}</p>
    <ul>{scopes.map(scope => <li key={scope.id}>
      <strong className="scope-title">{scope.title}{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</strong>
      <span className="muted">{scope.description}</span>
      {scope.reason && <span className="mini-reason">{t('Why the app needs it: {reason}', { reason: scope.reason })}</span>}
    </li>)}</ul>
    <ErrorMessage>{t(error)}</ErrorMessage>
    <div className="mini-consent-actions">
      <Button variant="primary" disabled={busy} onClick={agree}>{busy ? t('Please wait…') : t('Allow and open')}</Button>
      <Button onClick={cancel}>{t('Cancel')}</Button>
    </div>
  </section>
}
