import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Link2, Phone, Plus, Send, Trash2 } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { api } from '../api'
import { useT } from '../i18n'
import { Button, ErrorMessage, Switch } from './ui'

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

/** One contact as a settings row: who sees it in words, and the switch for it. */
function ContactRow({ icon: Icon, title, shared, label, share, children }: {
  icon: LucideIcon; title: string; shared?: Visibility; label: string; share: (value: Visibility) => void; children?: ReactNode
}) {
  const t = useT()
  return <li className="list-row contact-line">
    <div className="tile-icon"><Icon size={19} aria-hidden /></div>
    <div className="row-copy"><strong>{title}</strong>{shared && <span>{shared === 'students' ? t('Visible to students') : t('Private')}</span>}</div>
    {shared && <Switch label={label} on={shared === 'students'} change={on => share(on ? 'students' : 'nobody')} />}
    {children}
  </li>
}

export function ContactsFields({ contacts, change }: { contacts: Contacts; change: (contacts: Contacts) => void }) {
  const t = useT()
  const share = (patch: Partial<Contacts['sharing']>) => change({ ...contacts, sharing: { ...contacts.sharing, ...patch } })
  const row = (index: number, patch: Partial<Contacts['other'][number]>) => change({ ...contacts, other: contacts.other.map((item, at) => at === index ? { ...item, ...patch } : item) })
  return <ul className="item-list">
    {/* Without a username there is nothing to show or hide. */}
    <ContactRow icon={Send} title="Telegram" label={t('Who can see Telegram')} shared={contacts.telegram ? contacts.sharing.telegram : undefined} share={telegram => share({ telegram })}>
      <p className="muted">{contacts.telegram ? `@${contacts.telegram}` : t('No Telegram username yet. Add one in Telegram settings.')}</p>
    </ContactRow>
    <ContactRow icon={Phone} title={t('Phone number')} label={t('Who can see your phone')} shared={contacts.sharing.phone} share={phone => share({ phone })}>
      <input type="tel" aria-label={t('Phone number')} autoComplete="tel" pattern="\+?[0-9 \(\)\-]{5,25}" title={t('5 to 25 digits, spaces, parentheses or hyphens, with an optional leading +')} maxLength={26} value={contacts.phone ?? ''} onChange={event => change({ ...contacts, phone: event.target.value })} />
    </ContactRow>
    <ContactRow icon={Link2} title={t('Other contacts')} label={t('Who can see other contacts')} shared={contacts.other.length ? contacts.sharing.other : undefined} share={other => share({ other })}>
      {contacts.other.map((item, index) => <div className="contact-row" key={index}>
        <label>{t('Name of contact')}<input required maxLength={40} value={item.label} onChange={event => row(index, { label: event.target.value })} /></label>
        <label>{t('Link or username')}<input required maxLength={120} value={item.value} onChange={event => row(index, { value: event.target.value })} /></label>
        <button type="button" className="icon-button" aria-label={t('Remove contact')} onClick={() => change({ ...contacts, other: contacts.other.filter((_, at) => at !== index) })}><Trash2 size={17} aria-hidden /></button>
      </div>)}
      {contacts.other.length < 5 && <Button icon={Plus} onClick={() => change({ ...contacts, other: [...contacts.other, { label: '', value: '' }] })}>{t('Add contact')}</Button>}
    </ContactRow>
  </ul>
}

export function ContactsForm({ account, submitLabel, saved, actions }: {
  account: string; submitLabel: string; saved?: () => void | Promise<void>
  /** Places the submit button among other actions. */
  actions?: (submit: ReactNode) => ReactNode
}) {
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

  if (!contacts) return <>
    {error ? <><ErrorMessage>{t(error)}</ErrorMessage><Button onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button></>
      : <p role="status" className="muted">{t('Loading your contacts…')}</p>}
    {actions?.(null)}
  </>
  const button = <Button type="submit" variant="primary" disabled={busy}>{busy ? t('Saving…') : submitLabel}</Button>
  return <form className="form" onSubmit={submit}>
    <ContactsFields contacts={contacts} change={value => { setContacts(value); setDone(false) }} />
    <ErrorMessage>{t(error)}</ErrorMessage>
    {actions ? actions(button) : button}
    {done && <p role="status" className="muted">{t('Saved')}</p>}
  </form>
}
