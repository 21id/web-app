import { useState } from 'react'
import { api } from '../../api'
import type { Method } from '../../api'
import type { StudentDetails } from '../../api-admin'
import { Button, Checkbox, Panel } from '../../components/ui'
import { localeNames, locales, useT } from '../../i18n'
import { Form, ReasonDialog, useAction } from './shared'

type Ask = { title: string; note?: string; confirm: string; run: (reason: string) => Promise<unknown> }

/** Every change asks why; the dialog is shared by all the student tabs. */
export function useReasoned(done: () => void) {
  const action = useAction(done)
  const [ask, setAsk] = useState<Ask>()
  return {
    busy: action.busy,
    ask: (value: Ask) => setAsk(value),
    notice: <>
      {action.notice}
      {ask && <ReasonDialog title={ask.title} note={ask.note} confirm={ask.confirm} close={() => setAsk(undefined)} submit={reason => {
        const { run } = ask
        setAsk(undefined)
        void action.run(async () => { await run(reason); done() })
      }} />}
    </>,
  }
}

export const studentPath = (id: string, rest: string) => `/admin/students/${encodeURIComponent(id)}/${rest}`
export const withReason = (path: string, reason: string) => `${path}?${new URLSearchParams({ reason })}`
export const send = (account: string, path: string, method: Method, body?: unknown) => api(path, method, body, account)

export function profileChanges(student: StudentDetails, form: FormData) {
  const before = { name: student.name ?? '', surname: student.surname ?? '', phone_number: student.phone_number ?? '' }
  const changes: Record<string, string> = {}
  for (const [key, value] of Object.entries(before)) {
    const next = String(form.get(key) ?? '').trim()
    if (next !== value) changes[key] = next
  }
  const language = String(form.get('language') ?? '')
  if (language) changes.language = language
  return changes
}

export function EditProfile({ account, student, done }: { account: string; student: StudentDetails; done: () => void }) {
  const t = useT()
  const action = useAction(done)
  const [nothing, setNothing] = useState(false)
  return <Panel title={t('Edit profile')}>
    <p className="muted">{t('Campus, wave and programme come from the school platform. Use “Update from platform”.')}</p>
    <Form key={JSON.stringify([student.name, student.surname, student.phone_number])} submit={form => {
      const changes = profileChanges(student, form)
      setNothing(!Object.keys(changes).length)
      if (!Object.keys(changes).length) return
      void action.run(async () => {
        await send(account, studentPath(student.id, 'profile'), 'PATCH', { reason: String(form.get('reason')).trim(), ...changes })
        done()
      })
    }}>
      <div className="field-grid">
        <label>{t('Name')}<input name="name" maxLength={80} defaultValue={student.name} /></label>
        <label>{t('Surname')}<input name="surname" maxLength={80} defaultValue={student.surname} /></label>
        <label>{t('Phone')}<input name="phone_number" maxLength={25} pattern="\+?[0-9 \(\)\-]{5,25}" defaultValue={student.phone_number ?? ''} /></label>
        <label>{t('Language')}<select name="language" defaultValue=""><option value="">{t('Keep current')}</option>{locales.map(value => <option key={value} value={value}>{localeNames[value]}</option>)}</select></label>
      </div>
      <label>{t('Reason')}<input name="reason" required minLength={4} maxLength={240} /></label>
      <Button type="submit" variant="primary" disabled={action.busy}>{t('Save profile')}</Button>
    </Form>
    {nothing && <p className="muted" role="status">{t('Nothing to change.')}</p>}
    {action.notice}
  </Panel>
}

export function StudentControls({ account, student, done }: { account: string; student: StudentDetails; done: () => void }) {
  const t = useT()
  const reasoned = useReasoned(done)
  const [until, setUntil] = useState('')
  const [direction, setDirection] = useState<'send' | 'receive'>('send')
  const [shared, setShared] = useState<string[]>([])
  const path = (rest: string) => studentPath(student.id, rest)
  const change = (title: string, rest: string, method: Method, body: Record<string, unknown>, note?: string) =>
    reasoned.ask({ title, note, confirm: title, run: reason => send(account, path(rest), method, { reason, ...body }) })
  return <Panel title={t('Privacy and limits')}>
    <div className="control-group">
      <h3>{t('Search')}</h3>
      <div className="manage-actions">
        <Button onClick={() => change(t('Hide from search'), 'search', 'PATCH', { hidden: true })}>{t('Hide from search')}</Button>
        <Button onClick={() => change(t('Show in search'), 'search', 'PATCH', { hidden: false })}>{t('Show in search')}</Button>
      </div>
    </div>
    <div className="control-group">
      <h3>{t('Contact sharing')}</h3>
      <p className="muted">{t('An administrator can only make sharing more private.')}</p>
      <div className="choice-grid">{[['telegram', 'Telegram'], ['phone', t('Phone')], ['other', t('Other contacts')]].map(([key, label]) => <Checkbox key={key} checked={shared.includes(key)} onChange={event => setShared(event.target.checked ? [...shared, key] : shared.filter(item => item !== key))}>{label}</Checkbox>)}</div>
      <Button disabled={!shared.length} onClick={() => change(t('Stop sharing'), 'sharing', 'PATCH', Object.fromEntries(shared.map(key => [key, 'nobody'])))}>{t('Stop sharing')}</Button>
    </div>
    <div className="control-group">
      <h3>{t('Notification pause')}</h3>
      <div className="form field-grid">
        <label>{t('Direction')}<select value={direction} onChange={event => setDirection(event.target.value as 'send' | 'receive')}><option value="send">{t('Sending')}</option><option value="receive">{t('Receiving')}</option></select></label>
        <label>{t('Until')}<input type="date" value={until} min={new Date(Date.now() + 86_400_000).toISOString().slice(0, 10)} onChange={event => setUntil(event.target.value)} /></label>
      </div>
      <div className="manage-actions">
        <Button disabled={!until} onClick={() => change(t('Pause notifications'), 'notification-pause', 'PUT', { direction, until: new Date(`${until}T23:59:59`).toISOString() })}>{t('Pause notifications')}</Button>
        <Button onClick={() => change(t('Clear the pause'), 'notification-pause', 'PUT', { direction, until: null })}>{t('Clear the pause')}</Button>
      </div>
    </div>
    <div className="control-group">
      <h3>{t('Card and photo')}</h3>
      <div className="manage-actions">
        {student.photo && <Button variant="danger" onClick={() => reasoned.ask({ title: t('Remove photo'), confirm: t('Remove photo'), note: t('The student is told by the bot.'), run: reason => send(account, withReason(path('photo'), reason), 'DELETE') })}>{t('Remove photo')}</Button>}
        <Button onClick={() => change(t('Mark as ADM card number'), 'adm', 'POST', {}, t('Only for a student without a card.'))}>{t('Mark as ADM card number')}</Button>
      </div>
    </div>
    {reasoned.notice}
  </Panel>
}
