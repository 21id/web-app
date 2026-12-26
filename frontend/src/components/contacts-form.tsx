import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { api } from '../api'
import { useT } from '../i18n'
import { Button, ErrorMessage } from './ui'

export type Visibility = 'students' | 'nobody'
export interface Contacts {
  telegram: string | null
  phone: string | null
  other: { label: string; value: string }[]
  sharing: { telegram: Visibility; phone: Visibility; other: Visibility }
}

export function contactsPayload({ phone, other, sharing }: Contacts) {
  return { phone: phone?.trim() || null, other: other.map(({ label, value }) => ({ label: label.trim(), value: value.trim() })), sharing }
}

function Audience({ label, value, change }: { label: string; value: Visibility; change: (value: Visibility) => void }) {
  const t = useT()
  return <label>{label}<select value={value} onChange={event => change(event.target.value as Visibility)}>
    <option value="students">{t('Visible to students')}</option>
    <option value="nobody">{t('Private')}</option>
  </select></label>
}

export function ContactsFields({ contacts, change }: { contacts: Contacts; change: (contacts: Contacts) => void }) {
  const t = useT()
  const share = (patch: Partial<Contacts['sharing']>) => change({ ...contacts, sharing: { ...contacts.sharing, ...patch } })
  const row = (index: number, patch: Partial<Contacts['other'][number]>) => change({ ...contacts, other: contacts.other.map((item, at) => at === index ? { ...item, ...patch } : item) })
  return <>
    <fieldset className="contact-group"><legend>Telegram</legend>
      <p className="muted">{contacts.telegram ? `@${contacts.telegram}` : t('No Telegram username yet. Add one in Telegram settings.')}</p>
      <Audience label={t('Who can see Telegram')} value={contacts.sharing.telegram} change={telegram => share({ telegram })} />
    </fieldset>
    <fieldset className="contact-group"><legend>{t('Phone number')}</legend>
      <label>{t('Phone number')}<input type="tel" autoComplete="tel" pattern="\+?[0-9 \(\)\-]{5,25}" title={t('5 to 25 digits, spaces, parentheses or hyphens, with an optional leading +')} maxLength={26} value={contacts.phone ?? ''} onChange={event => change({ ...contacts, phone: event.target.value })} /></label>
      <Audience label={t('Who can see your phone')} value={contacts.sharing.phone} change={phone => share({ phone })} />
    </fieldset>
    <fieldset className="contact-group"><legend>{t('Other contacts')}</legend>
      {contacts.other.map((item, index) => <div className="contact-row" key={index}>
        <label>{t('Name of contact')}<input required maxLength={40} value={item.label} onChange={event => row(index, { label: event.target.value })} /></label>
        <label>{t('Link or username')}<input required maxLength={120} value={item.value} onChange={event => row(index, { value: event.target.value })} /></label>
        <button type="button" className="icon-button" aria-label={t('Remove contact')} onClick={() => change({ ...contacts, other: contacts.other.filter((_, at) => at !== index) })}><Trash2 size={17} aria-hidden /></button>
      </div>)}
      {contacts.other.length < 5 && <Button icon={Plus} onClick={() => change({ ...contacts, other: [...contacts.other, { label: '', value: '' }] })}>{t('Add contact')}</Button>}
      <Audience label={t('Who can see other contacts')} value={contacts.sharing.other} change={other => share({ other })} />
    </fieldset>
  </>
}

export function ContactsForm({ account, submitLabel, saved }: { account: string; submitLabel: string; saved?: () => void | Promise<void> }) {
  const t = useT()
  const [contacts, setContacts] = useState<Contacts>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setError('')
    void api<Contacts>('/me/contacts', 'GET', undefined, account)
      .then(value => { if (active) setContacts(value) })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [account, attempt])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!contacts || busy) return
    setBusy(true)
    setError('')
    setDone(false)
    try {
      setContacts(await api<Contacts>('/me/contacts', 'PATCH', contactsPayload(contacts), account))
      setDone(true)
      await saved?.()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  if (!contacts) return error
    ? <><ErrorMessage>{t(error)}</ErrorMessage><Button onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button></>
    : <p role="status" className="muted">{t('Loading your contacts…')}</p>
  return <form className="form" onSubmit={submit}>
    <ContactsFields contacts={contacts} change={value => { setContacts(value); setDone(false) }} />
    <ErrorMessage>{t(error)}</ErrorMessage>
    <Button type="submit" variant="primary" disabled={busy}>{busy ? t('Saving…') : submitLabel}</Button>
    {done && <p role="status" className="muted">{t('Saved')}</p>}
  </form>
}
