import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { Languages, LogOut, Palette, Plus, Trash2, UserRound } from 'lucide-react'
import type { Save, Student } from '../api'
import { isLocale, localeNames, locales, useLocale, useT } from '../i18n'
import { ThemeSwitch } from '../components/navigation'
import { Button, Dialog, ErrorMessage, Heading, Panel, Row, useTitle } from '../components/ui'
import { returnTo, startSignIn } from '../signin-return'
import { settingsHref, settingsTabs } from '../settings-routes'
import './settings.css'

const titles: Record<typeof settingsTabs[number], string> = {
  preferences: 'Preferences',
  security: 'Security',
  accounts: 'Accounts',
  apps: 'Apps and privacy',
}

/** One frame for every settings page: the same heading, tabs, column width and rows. */
export function SettingsLayout({ page, signOut, busy, children }: { page: typeof settingsTabs[number]; signOut?: () => void; busy: boolean; children: ReactNode }) {
  const t = useT()
  // After the heading's own title: the tabs of the browser tell the sections apart.
  useTitle(`${t(titles[page])} · ${t('Settings')}`)
  useEffect(() => { document.querySelector('.section-nav [aria-current]')?.scrollIntoView?.({ block: 'nearest', inline: 'center' }) }, [page])
  return <div className="settings">
    <Heading title={t('Settings')} action={signOut && <Button icon={LogOut} disabled={busy} onClick={signOut}>{t('Sign out')}</Button>} />
    <nav className="section-nav" aria-label={t('Settings')}>
      {settingsTabs.map(key => <a key={key} href={settingsHref(key)} aria-current={key === page ? 'page' : undefined}>{t(titles[key])}</a>)}
    </nav>
    <div className="settings-sections">{children}</div>
  </div>
}

export function PreferencesSettings({ student, save, busy, error }: { student: Student; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const { locale, setLocale } = useLocale()
  async function changeLanguage(language: string) {
    if (isLocale(language) && await save('/me/language', 'PATCH', { language })) setLocale(language)
  }
  return <Panel title={t('Language and theme')}>
    <ul className="item-list">
      <Row icon={Languages} title={t('Language')} detail={t('Also used by the bot.')}>
        <select name="language" aria-label={t('Language')} value={student.language && isLocale(student.language) ? student.language : locale} onChange={event => { void changeLanguage(event.currentTarget.value) }} disabled={busy}>{locales.map(code => <option key={code} value={code} lang={code}>{localeNames[code]}</option>)}</select>
      </Row>
      <Row icon={Palette} title={t('Theme')} detail={t('This device only.')}><ThemeSwitch /></Row>
    </ul>
    <ErrorMessage>{error}</ErrorMessage>
  </Panel>
}

/** Why the hosted sign-in came back without the new account. */
const signInNotes: Record<string, string> = {
  account_limit: 'You already have 8 linked accounts. Remove one first.',
  expired: 'The sign-in took too long or was already used. Try again.',
  cancelled: 'Sign-in was cancelled. No account was added.',
  unavailable: 'Sign-in is not answering right now. Try again later.',
  failed: 'The account was not added. Try again.',
}

export function AccountSettings({ student, save, busy, error, signInCode }: { student: Student; save: Save; busy: boolean; error: string; signInCode?: string | null }) {
  const t = useT()
  const [removing, setRemoving] = useState<Student['accounts'][number]>()
  const note = signInCode && (Object.hasOwn(signInNotes, signInCode) ? signInNotes[signInCode] : signInNotes.failed)
  return <>
    {note && (signInCode === 'cancelled' ? <p className="muted" role="status">{t(note)}</p> : <ErrorMessage>{note}</ErrorMessage>)}
    <Panel title={t('Linked accounts')} action={<a className="button secondary" href={startSignIn} onClick={() => returnTo(settingsHref('accounts'))}><Plus size={17} aria-hidden />{t('Add account')}</a>}>
      <p className="muted">{t('Switch between your School 21 identities.')} {t('To add one, sign in to it in any way. The accounts here stay signed in.')}</p>
      <ul className="item-list">
        {student.accounts.map(account => <Row key={account.id} icon={UserRound} title={account.nickname}>
          {account.main ? <span className="chip verified">{t('Active')}</span> : <>
            <Button disabled={busy} onClick={() => { void save(`/accounts/${encodeURIComponent(account.id)}/main`, 'POST', {}) }}>{t('Switch')}</Button>
            <button className="icon-button" aria-label={t('Remove {name}', { name: account.nickname })} disabled={busy} onClick={() => setRemoving(account)}><Trash2 size={18} /></button>
          </>}
        </Row>)}
      </ul>
    </Panel>
    {removing && <Dialog title={t('Remove {name}?', { name: removing.nickname })} close={() => setRemoving(undefined)}>
      <p className="muted">{t('You can sign in again to add this account back.')}</p><ErrorMessage>{error}</ErrorMessage>
      <div className="dialog-actions"><Button onClick={() => setRemoving(undefined)}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={busy} onClick={async () => { if (await save(`/accounts/${encodeURIComponent(removing.id)}`, 'DELETE')) setRemoving(undefined) }}>{busy ? t('Working…') : t('Remove account')}</Button></div>
    </Dialog>}
  </>
}
