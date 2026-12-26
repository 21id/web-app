import { useState } from 'react'
import { Check, ShieldAlert, ShieldCheck, UserRound } from 'lucide-react'
import { Avatar, Button, ErrorMessage } from '../components/ui'
import { SlideConfirm } from '../components/slide-confirm'
import { useT } from '../i18n'
import type { MiniApp, MiniScope } from './api'
import { AppGlyph, useAppColour } from './glyph'

export interface ConsentAccount { nickname: string; name?: string; surname?: string; photo_url?: string }

/** The portal's copy of the OAuth consent screen: nothing is granted until the student slides
    or presses Allow, and optional permissions start unchecked. */
export function Consent({ app, account, host, scopes, busy, error, agree, cancel }: {
  app: MiniApp; account: ConsentAccount; host: string; scopes: MiniScope[]; busy: boolean; error: string
  agree: (chosen: string[]) => void; cancel: () => void
}) {
  const t = useT()
  const colour = useAppColour(app)
  const [chosen, setChosen] = useState<string[]>([])
  const locked = scopes.filter(scope => scope.locked)
  const optional = scopes.filter(scope => !scope.locked)
  const allow = () => agree([...locked.map(scope => scope.id), ...chosen])
  const detail = (scope: MiniScope) => <span>
    <strong className="scope-title">{scope.title}{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</strong>
    {scope.description && <small>{scope.description}</small>}
    {scope.reason && <small>{t('Why the app needs it: {reason}', { reason: scope.reason })}</small>}
  </span>
  const fullName = [account.name, account.surname].filter(Boolean).join(' ')

  return <section className="mini-consent" aria-labelledby="mini-consent-title">
    <div className="consent-account">
      <Avatar url={account.photo_url || undefined} nickname={account.nickname} />
      <span><strong>{account.nickname}</strong>{fullName && <small>{fullName}</small>}</span>
    </div>
    <AppGlyph app={app} style={colour} />
    <h2 id="mini-consent-title">{t('Sign in to')} <span className="accent">{app.name}</span></h2>
    {app.test
      ? <p className="consent-trust warn"><ShieldAlert size={16} aria-hidden />{t('Test app, not reviewed')}</p>
      : <p className="consent-trust"><ShieldCheck size={16} aria-hidden />{t('Reviewed by 21ID')}</p>}
    {app.description && <p className="consent-about">{app.description}</p>}
    <p className="consent-intro">{t('By continuing, 21ID will provide access to the data below to website')} <b>{host}</b></p>
    <div className="consent-box">
      <h3><UserRound size={18} aria-hidden />{t('21ID account data')}</h3>
      {locked.length > 0 && <ul>{locked.map(scope => <li key={scope.id}>{detail(scope)}</li>)}</ul>}
      {optional.length > 0 && <fieldset>
        <legend>{t('Optional')}</legend>
        {optional.map(scope => <label key={scope.id} className="scope-option">
          <input type="checkbox" name="scope" value={scope.id} checked={chosen.includes(scope.id)}
            onChange={event => setChosen(current => event.target.checked ? [...current, scope.id] : current.filter(id => id !== scope.id))} />
          <span className="scope-check" aria-hidden><Check size={15} strokeWidth={2.5} /></span>
          {detail(scope)}
        </label>)}
      </fieldset>}
      <p className="consent-hint">{t('You can remove this access later under Connected apps.')}</p>
    </div>
    <ErrorMessage>{t(error)}</ErrorMessage>
    <SlideConfirm label={t('Authorize as {login}', { login: account.nickname })} disabled={busy} onConfirm={allow}>
      {t('Slide to authorize as')} <b>{account.nickname}</b>
    </SlideConfirm>
    <div className="mini-consent-actions">
      <Button variant="primary" disabled={busy} onClick={allow}>{busy ? t('Please wait…') : t('Allow and open')}</Button>
      <Button variant="danger" onClick={cancel}>{t('Cancel')}</Button>
    </div>
  </section>
}
