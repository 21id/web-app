import { useState } from 'react'
import type { ReactNode } from 'react'
import { KeyRound, Laptop, MessagesSquare, ShieldOff, StickyNote, Users } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { CursorPage } from '../../api-admin'
import { Button, Empty, Panel, Row } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, Loaded, Pager, useAction, useResource, when, words } from './shared'
import { useMethodLabel } from './sign-ins'
import { send, studentPath, useReasoned, withReason } from './student-edit'

type Session = { id: string; label: string; device: string; method: string; last_seen: string; expires: string }
type Factors = { passkeys: { id: string; name: string; created_at: string; last_used_at: string | null }[]; id_cards: { id: string; status: string; card_type: string; technology: string }[]; face: boolean }
type Grants = { grants: { client_id: string; name: string; scopes: string[] }[]; mini_consents: { app_id: string; name: string; scopes: string[]; granted_at: string }[] }
type OwnedApp = { id: string; name: string; status: string; role: string; mini_slug: string | null }
type Cards = { digital: { student_id: string; document: string; issued_at: string | null } | null; physical: { id: string; status: string; card_type: string; created_at: string }[]; adm: boolean }
type MessageRow = { id: string; source: 'app' | 'student' | 'notice'; kind: string | null; from: string | null; to: string | null; app: string | null; at: string; status: string | null }
type Report = { id: string; nickname: string; created_at: string; resolved_at: string | null }
type Note = { id: string; text: string; author: string; at: string }

type Props = { account: string; id: string }

function useStudent<T>(account: string, id: string, rest: string) {
  return useResource<T>(studentPath(id, rest), account)
}

function List<T>({ rows, empty, icon, children }: { rows: T[]; empty: string; icon: LucideIcon; children: (row: T) => ReactNode }) {
  return rows.length ? <ul className="item-list">{rows.map(children)}</ul> : <Empty icon={icon} title={empty} />
}

export function Security({ account, id }: Props) {
  const t = useT()
  const method = useMethodLabel()
  const sessions = useStudent<{ items: Session[] }>(account, id, 'sessions')
  const factors = useStudent<Factors>(account, id, 'factors')
  const reload = () => { sessions.reload(); factors.reload() }
  const reasoned = useReasoned(reload)
  const note = t('The student is told by the bot. This needs a recent sign-in.')
  const remove = (title: string, rest: string) => reasoned.ask({ title, note, confirm: title, run: reason => send(account, withReason(studentPath(id, rest), reason), 'DELETE') })
  const post = (title: string, rest: string) => reasoned.ask({ title, note, confirm: title, run: reason => send(account, studentPath(id, rest), 'POST', { reason }) })
  return <>
    {reasoned.notice}
    <Loaded resource={sessions}>{({ items }) => <Panel title={t('Sessions')} action={items.length > 0 && <Button variant="danger" disabled={reasoned.busy} onClick={() => post(t('End all sessions'), 'sessions/end-all')}>{t('End all sessions')}</Button>}>
      <List rows={items} empty={t('No active sessions.')} icon={Laptop}>{row => <Row key={row.id} icon={Laptop} title={row.device || row.label} detail={[method(row.method), t('Last seen {date}', { date: when(row.last_seen) }), t('Expires {date}', { date: when(row.expires) })].join(' · ')}>
        <Button disabled={reasoned.busy} onClick={() => remove(t('End session'), `sessions/${encodeURIComponent(row.id)}`)}>{t('End session')}</Button>
      </Row>}</List>
    </Panel>}</Loaded>
    <Loaded resource={factors}>{data => <>
      <Panel title={t('Passkeys and ID cards')} action={(data.passkeys.length > 0 || data.id_cards.length > 0) && <Button variant="danger" disabled={reasoned.busy} onClick={() => remove(t('Remove all passkeys and ID cards'), 'factors')}>{t('Remove all')}</Button>}>
        <List rows={data.passkeys} empty={t('No passkeys.')} icon={KeyRound}>{row => <Row key={row.id} icon={KeyRound} title={row.name || t('Passkey')} detail={[t('Added {date}', { date: when(row.created_at) }), row.last_used_at && t('Last used {date}', { date: when(row.last_used_at) })].filter(Boolean).join(' · ')}>
          <Button disabled={reasoned.busy} onClick={() => remove(t('Remove passkey'), `passkeys/${encodeURIComponent(row.id)}`)}>{t('Remove')}</Button>
        </Row>}</List>
        {data.id_cards.length > 0 && <ul className="item-list">{data.id_cards.map(row => <Row key={row.id} icon={KeyRound} title={t('ID card')} detail={[row.card_type, row.technology, row.status].filter(Boolean).join(' · ')} />)}</ul>}
      </Panel>
      <Panel title="Face ID" action={data.face && <Button variant="danger" disabled={reasoned.busy} onClick={() => post(t('Remove Face ID'), 'face/remove')}>{t('Remove Face ID')}</Button>}>
        <p className="muted">{t(data.face ? 'Face ID is set up.' : 'Face ID is not set up.')}</p>
      </Panel>
    </>}</Loaded>
  </>
}

export function Access({ account, id }: Props) {
  const t = useT()
  const grants = useStudent<Grants>(account, id, 'grants')
  const apps = useStudent<{ items: OwnedApp[] }>(account, id, 'apps')
  const reasoned = useReasoned(grants.reload)
  const revoke = (title: string, rest: string) => reasoned.ask({ title, confirm: title, note: t('This needs a recent sign-in.'), run: reason => send(account, withReason(studentPath(id, rest), reason), 'DELETE') })
  return <>
    {reasoned.notice}
    <Loaded resource={grants}>{data => <>
      <Panel title={t('Connected apps')}>
        <List rows={data.grants} empty={t('No apps connected.')} icon={ShieldOff}>{row => <Row key={row.client_id} icon={KeyRound} title={row.name || row.client_id} detail={row.scopes.join(', ')}>
          <Button disabled={reasoned.busy} onClick={() => revoke(t('Revoke access'), `grants/${encodeURIComponent(row.client_id)}`)}>{t('Revoke')}</Button>
        </Row>}</List>
      </Panel>
      <Panel title={t('Mini-app consents')}>
        <List rows={data.mini_consents} empty={t('No mini-app consents.')} icon={ShieldOff}>{row => <Row key={row.app_id} icon={KeyRound} title={row.name || row.app_id} detail={[row.scopes.join(', '), when(row.granted_at)].filter(Boolean).join(' · ')}>
          <Button disabled={reasoned.busy} onClick={() => revoke(t('Revoke access'), `mini-consents/${encodeURIComponent(row.app_id)}`)}>{t('Revoke')}</Button>
        </Row>}</List>
      </Panel>
    </>}</Loaded>
    <Loaded resource={apps}>{({ items }) => <Panel title={t('Apps this student runs')}>
      <List rows={items} empty={t('No apps.')} icon={ShieldOff}>{row => <Row key={row.id} icon={KeyRound} title={row.name} detail={[t(words(row.role)), row.status && t(words(row.status)), row.mini_slug].filter(Boolean).join(' · ')}>
        <a className="button secondary" href={`/admin/apps/${encodeURIComponent(row.id)}`}>{t('Open')}</a>
      </Row>}</List>
    </Panel>}</Loaded>
  </>
}

export function StudentCommunities({ account, id }: Props) {
  const t = useT()
  const resource = useStudent<{ items: { id: string; title: string }[] }>(account, id, 'communities')
  return <Loaded resource={resource}>{({ items }) => <Panel title={t('Communities')}>
    <List rows={items} empty={t('Not in any community.')} icon={Users}>{row => <Row key={row.id} icon={Users} title={row.title || row.id}>
      <a className="button secondary" href={`/admin/communities/${encodeURIComponent(row.id)}`}>{t('Open')}</a>
    </Row>}</List>
  </Panel>}</Loaded>
}

const sources = { app: 'From an app', student: 'Student to student', notice: 'Notice' } as const

export function StudentMessages({ account, id }: Props) {
  const t = useT()
  const [after, setAfter] = useState<string[]>([])
  const resource = useStudent<CursorPage<MessageRow>>(account, id, 'messages' + (after.length ? '?after=' + encodeURIComponent(after[after.length - 1]) : ''))
  return <>
    <p className="muted">{t('Who, which app, when and whether it arrived. Message texts are never shown.')}</p>
    <Loaded resource={resource}>{page => <>
      {page.items.length ? <div className="table-wrap"><table className="data-table cards">
        <thead><tr><th>{t('Time')}</th><th>{t('Source')}</th><th>{t('From')}</th><th>{t('To')}</th><th>{t('App')}</th><th>{t('Status')}</th></tr></thead>
        <tbody>{page.items.map(row => <tr key={row.source + row.id}>
          <td data-label={t('Time')} className="mono">{when(row.at)}</td>
          <td data-label={t('Source')}>{t(sources[row.source])}</td>
          <td data-label={t('From')}>{row.from ?? '—'}</td>
          <td data-label={t('To')}>{row.to ?? '—'}</td>
          <td data-label={t('App')}>{row.app ?? '—'}</td>
          <td data-label={t('Status')}>{row.status ? t(words(row.status)) : '—'}</td>
        </tr>)}</tbody>
      </table></div> : <Panel><Empty icon={MessagesSquare} title={t('No messages.')} /></Panel>}
      <Pager previous={after.length ? () => setAfter(after.slice(0, -1)) : undefined} next={page.next ? () => setAfter([...after, page.next!]) : undefined} />
    </>}</Loaded>
  </>
}

export function StudentCards({ account, id, nickname }: Props & { nickname: string }) {
  const t = useT()
  const resource = useStudent<Cards>(account, id, 'cards')
  return <Loaded resource={resource}>{data => <>
    <Panel title={t('Digital card')} action={<a className="panel-link" href={'/admin/cards/registry?' + new URLSearchParams({ q: nickname })}>{t('Open in the registry')}</a>}>
      {data.digital ? <dl className="management-pairs">
        <div><dt>{t('Student ID')}</dt><dd className="mono">{data.digital.student_id}</dd></div>
        <div><dt>{t('Document')}</dt><dd className="mono">{data.digital.document}</dd></div>
        <div><dt>{t('Issued')}</dt><dd>{when(data.digital.issued_at) || '—'}</dd></div>
      </dl> : <p className="muted">{t('Card not issued yet')}</p>}
      {data.adm && <p className="chip">ADM</p>}
    </Panel>
    <Panel title={t('Physical cards')}>
      {data.physical.length ? <ul className="item-list">{data.physical.map(row => <Row key={row.id} icon={KeyRound} title={row.card_type || t('ID card')} detail={[t(words(row.status)), when(row.created_at)].filter(Boolean).join(' · ')} />)}</ul> : <p className="muted">{t('No physical cards.')}</p>}
    </Panel>
  </>}</Loaded>
}

export function Reports({ account, id }: Props) {
  const t = useT()
  const resource = useStudent<{ against: Report[]; made: Report[] }>(account, id, 'reports')
  const list = (rows: Report[]) => rows.length ? <ul className="item-list">{rows.map(row => <Row key={row.id} icon={Users} title={row.nickname} detail={[when(row.created_at), row.resolved_at ? t('Resolved') : t('Open')].filter(Boolean).join(' · ')} />)}</ul> : <p className="muted">{t('No reports.')}</p>
  return <Loaded resource={resource}>{data => <Panel title={t('Reports')} action={<a className="panel-link" href="/admin/settings/reports">{t('Open reports')}</a>}>
    <h3>{t('Against this student')}</h3>{list(data.against)}
    <h3>{t('Made by this student')}</h3>{list(data.made)}
  </Panel>}</Loaded>
}

export function Notes({ account, id }: Props) {
  const t = useT()
  const resource = useStudent<{ items: Note[] }>(account, id, 'notes')
  const action = useAction()
  const [round, setRound] = useState(0)
  return <>
    <Panel title={t('Add a note')}>
      <p className="muted">{t('Only administrators see notes.')}</p>
      <Form key={round} submit={form => void action.run(async () => {
        await send(account, studentPath(id, 'notes'), 'POST', { text: String(form.get('text')).trim() })
        setRound(value => value + 1)
        resource.reload()
      })}>
        <label>{t('Note')}<textarea name="text" required maxLength={1000} rows={3} /></label>
        <Button type="submit" variant="primary" disabled={action.busy}>{t('Add note')}</Button>
      </Form>
      {action.notice}
    </Panel>
    <Loaded resource={resource}>{({ items }) => <Panel title={t('Notes')}>
      {items.length ? <ul className="note-list">{items.map(row => <li key={row.id}><p>{row.text}</p><small>{[row.author, when(row.at)].filter(Boolean).join(' · ')}</small></li>)}</ul> : <Empty icon={StickyNote} title={t('No notes yet.')} />}
    </Panel>}</Loaded>
  </>
}
