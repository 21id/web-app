import { useState } from 'react'
import { Check, ShieldAlert, ShieldCheck, UserRound } from 'lucide-react'
import { Avatar, Button, ErrorMessage } from '../components/ui'
import { SlideConfirm } from '../components/slide-confirm'
import { useT } from '../i18n'
import type { MiniApp, MiniScope } from './api'
import { AppGlyph, useAppColour } from './glyph'

export interface ConsentAccount { nickname: string; name?: string; surname?: string; photo_url?: string }

/** The portal's copy of the OAuth consent screen: nothing is granted until the student slides
    or presses Allow, and optional permissions start unchecked. Over a running app there is the
    slider only, which an app cannot make a student tap by accident. */
export function Consent({ app, account, host, scopes, busy, error, action, needed, signIn, held, agree, cancel }: {
  app: MiniApp; account: ConsentAccount; host: string; scopes: MiniScope[]; busy: boolean; error: string
  /** Text of the main button when something else than opening the app follows. */
  action?: string
  /** For a widget: the permissions it uses itself. They come first, apart from the rest of the app. */
  needed?: string[]
  /** The app is open and asked for the student: what every app gets is listed too, and its own words. */
  signIn?: { reason: string }
  /** Not yet: nothing can be agreed to. */
  held?: boolean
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
  const option = (scope: MiniScope) => <label key={scope.id} className="scope-option">
    <input type="checkbox" name="scope" value={scope.id} checked={chosen.includes(scope.id)}
      onChange={event => setChosen(current => event.target.checked ? [...current, scope.id] : current.filter(id => id !== scope.id))} />
    <span className="scope-check" aria-hidden><Check size={15} strokeWidth={2.5} /></span>
    {detail(scope)}
  </label>
  const group = (title: string, inGroup: (scope: MiniScope) => boolean, note: string) => {
    const [fixed, free] = [locked.filter(inGroup), optional.filter(inGroup)]
    return <div className="consent-group" role="group" aria-label={title}>
      <h4>{title}</h4>
      {note && <p>{note}</p>}
      {fixed.length > 0 && <ul>{fixed.map(scope => <li key={scope.id}>{detail(scope)}</li>)}</ul>}
      {free.map(option)}
    </div>
  }
  const own = (scope: MiniScope) => Boolean(needed?.includes(scope.id))
  const others = scopes.filter(scope => !own(scope))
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
    {signIn?.reason && <p className="consent-words"><small>{t('{name} says:', { name: app.name })}</small><q>{signIn.reason}</q></p>}
    <p className="consent-intro">{t('By continuing, 21ID will provide access to the data below to website')} <b>{host}</b></p>
    <div className="consent-box">
      <h3><UserRound size={18} aria-hidden />{t('21ID account data')}</h3>
      {needed ? <>
        {group(t('Needed by this widget'), own, scopes.some(own) ? '' : t('This widget needs no permissions.'))}
        {others.length > 0 && group(t('Other permissions this app asks for'), scope => !own(scope), [
          others.some(scope => !scope.locked) && t('You can decline those with a box: leave it empty.'),
          others.some(scope => scope.locked) && t('Those without a box are needed to use the app.'),
          t('Your answer also applies when you open the app.'),
        ].filter(Boolean).join(' '))}
      </> : <>
      {signIn && <div className="consent-required" role="group" aria-label={t('Every app you sign in to')}>
        <ul><li><Check size={16} strokeWidth={2.5} aria-hidden /><span><strong className="scope-title">{t('Your nickname, campus and wave')}</strong></span></li></ul>
      </div>}
      {locked.length > 0 && <div className="consent-required" role="group" aria-label={t('Comes with the app')}>
        <h4>{t('Comes with the app')}</h4>
        <ul>{locked.map(scope => <li key={scope.id}><Check size={16} strokeWidth={2.5} aria-hidden />{detail(scope)}</li>)}</ul>
      </div>}
      {optional.length > 0 && <fieldset>
        <legend>{t('Optional')}</legend>
        {optional.map(option)}
      </fieldset>}
      </>}
      <p className="consent-hint">{t('You can remove this access later under Connected apps.')}</p>
    </div>
    {/* Stays at the bottom while the permissions scroll under it. */}
    <div className="consent-foot">
      <ErrorMessage>{t(error)}</ErrorMessage>
      <SlideConfirm label={t('Authorize as {login}', { login: account.nickname })} disabled={busy || held} slideOnly={Boolean(signIn)} onConfirm={allow}>
        {t('Slide to authorize as')} <b>{account.nickname}</b>
      </SlideConfirm>
      <div className="mini-consent-actions">
        {signIn ? busy && <p role="status">{t('Please wait…')}</p>
          : <Button variant="primary" disabled={busy || held} onClick={allow}>{busy ? t('Please wait…') : action ?? t('Allow and open')}</Button>}
        <Button variant="danger" onClick={cancel}>{t('Cancel')}</Button>
      </div>
    </div>
  </section>
}
