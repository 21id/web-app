import { useCallback, useEffect, useRef, useState } from 'react'
import { Ban, History, Laptop, LogOut } from 'lucide-react'
import { api } from '../api'
import type { Save, Student } from '../api'
import { Button, Dialog, Empty, ErrorMessage, Panel, Row } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { actionLabel, deviceName, methodLabels } from './security-labels'

export interface SecurityEvent { id: string; at: string; action: string; outcome: 'ok' | 'denied' | 'failed'; method: string | null; ip: string | null; user_agent: string | null }
interface Block { id: string; kind: 'user' | 'app'; name: string; created_at: string }

function useDate() {
  const { locale } = useLocale()
  const format = new Intl.DateTimeFormat(locale === 'uz_new' ? 'uz' : locale, { dateStyle: 'medium', timeStyle: 'short' })
  return (value: string) => format.format(new Date(value))
}

export function EventList({ events }: { events: SecurityEvent[] }) {
  const t = useT()
  const date = useDate()
  if (!events.length) return <Empty icon={History} title={t('No activity yet.')} />
  return <ul className="item-list">{events.map(event => <Row key={event.id} icon={History}
    title={t(actionLabel(event.action))}
    detail={[date(event.at), event.method && t(methodLabels[event.method] ?? event.method), event.ip, event.user_agent && deviceName(event.user_agent)].filter(Boolean).join(' · ')}>
    {event.outcome !== 'ok' && <span className="chip">{t(event.outcome === 'denied' ? 'Blocked' : 'Failed')}</span>}
  </Row>)}</ul>
}

export function SecurityHistory({ account }: { account: string }) {
  const t = useT()
  const [events, setEvents] = useState<SecurityEvent[]>()
  const [next, setNext] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async (after?: string) => {
    setBusy(true)
    setError('')
    try {
      const page = await api<{ items: SecurityEvent[]; next: string | null }>(`/me/security-events${after ? `?after=${encodeURIComponent(after)}` : ''}`, 'GET', undefined, account)
      setEvents(previous => after ? [...(previous ?? []), ...page.items] : page.items)
      setNext(page.next)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }, [account])
  useEffect(() => { void load() }, [load])
  const section = useRef<HTMLDivElement>(null)
  const loaded = events !== undefined
  // The bot links to /security: bring the history into view once it has its height.
  useEffect(() => { if (loaded && window.location.pathname === '/security') section.current?.scrollIntoView() }, [loaded])

  return <div ref={section} className="profile-wide"><Panel title={t('Security history')}>
    <ErrorMessage>{t(error)}</ErrorMessage>
    {events ? <EventList events={events} /> : !error && <p role="status" className="muted">{t('Loading history…')}</p>}
    {error && <Button onClick={() => { void load(events && next || undefined) }} disabled={busy}>{t('Try again')}</Button>}
    {next && !error && <Button onClick={() => { void load(next) }} disabled={busy}>{busy ? t('Loading history…') : t('Show more')}</Button>}
  </Panel></div>
}

export function EndSessionsDialog({ save, busy, error, close }: { save: Save; busy: boolean; error: string; close: () => void }) {
  const t = useT()
  return <Dialog title={t('End all sessions?')} close={close}>
    <p className="muted">{t('You will be signed out on every device, including this one.')}</p>
    <ErrorMessage>{error}</ErrorMessage>
    <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button><Button variant="danger" disabled={busy} onClick={async () => { if (await save('/me/sessions/end', 'POST')) close() }}>{t('End all sessions')}</Button></div>
  </Dialog>
}

export function Devices({ devices, save, busy, error }: { devices: Student['devices']; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const date = useDate()
  const [confirming, setConfirming] = useState(false)
  return <Panel title={t('Devices')} className="profile-wide">
    {devices.length ? <ul className="item-list">{devices.map(device => <Row key={device.id} icon={Laptop} title={device.label} detail={device.current ? t('This device') : t('Last used {date}', { date: date(device.last_seen) })}>
      {!device.current && <Button disabled={busy} onClick={() => { void save(`/devices/${encodeURIComponent(device.id)}`, 'DELETE') }}>{t('Sign out')}</Button>}
    </Row>)}</ul> : <p className="muted">{t('No devices to show.')}</p>}
    <Button icon={LogOut} variant="danger" disabled={busy} onClick={() => setConfirming(true)}>{t('End all sessions')}</Button>
    {confirming && <EndSessionsDialog save={save} busy={busy} error={error} close={() => setConfirming(false)} />}
  </Panel>
}

export function BlockedList({ account }: { account: string }) {
  const t = useT()
  const [blocks, setBlocks] = useState<Block[]>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let active = true
    setError('')
    void api<{ items: Block[] }>('/me/blocks', 'GET', undefined, account)
      .then(result => { if (active) setBlocks(result.items) })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [account, attempt])

  async function unblock(id: string) {
    setBusy(true)
    setError('')
    try {
      await api(`/me/blocks/${encodeURIComponent(id)}`, 'DELETE', undefined, account)
      setBlocks(previous => previous?.filter(block => block.id !== id))
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return <Panel title={t('Blocked')} className="profile-wide">
    <ErrorMessage>{t(error)}</ErrorMessage>
    {!blocks ? error ? <Button onClick={() => setAttempt(value => value + 1)}>{t('Try again')}</Button> : <p role="status" className="muted">{t('Loading blocked list…')}</p>
      : blocks.length ? <ul className="item-list">{blocks.map(block => <Row key={block.id} icon={Ban} title={block.name} detail={block.kind === 'app' ? t('App') : t('Student')}>
        <Button disabled={busy} onClick={() => { void unblock(block.id) }}>{t('Unblock')}</Button>
      </Row>)}</ul> : <p className="muted">{t('You have not blocked anyone.')}</p>}
  </Panel>
}
