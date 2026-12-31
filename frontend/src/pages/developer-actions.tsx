import { useCallback, useState } from 'react'
import type { FormEvent } from 'react'
import { Plus, Zap } from 'lucide-react'
import { errorText, createAction, languages, listActions, submitAction, updateAction, validateAction } from '../api-platform'
import type { ActionInput, ActionStatus, AppAction, Translations } from '../api-platform'
import { Button, Checkbox, Empty, ErrorMessage, Panel } from '../components/ui'
import { localeNames, useLocale, useT } from '../i18n'
import { ReviewState } from '../components/review-state'
import { formatDate, LoadState, useResource } from './developer-ui'

const statusNames: Record<ActionStatus, string> = { draft: 'Sandbox only', pending: 'Pending review', approved: 'Approved', rejected: 'Rejected' }
const blank = (): Translations => ({ en: '', ru: '', uz: '', uz_new: '', tg: '' })

export function ActionCard({ action, slug, busy, edit, submit }: { action: AppAction; slug: string; busy: boolean; edit: () => void; submit: () => void }) {
  const t = useT()
  const { locale } = useLocale()
  const withdrawn = Boolean(action.withdrawn_at)
  return <li className="action-card">
    <div className="action-head"><strong>{action.titles[locale] || action.titles.en}</strong>
      <span className={`chip ${action.status === 'approved' ? 'verified' : action.status === 'rejected' ? 'danger-chip' : ''}`}>{withdrawn ? t('Withdrawn') : t(statusNames[action.status])}</span>
      {action.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</div>
    <p className="muted">{action.descriptions[locale] || action.descriptions.en}</p>
    <code>app.{slug}.{action.name}</code>
    {action.status === 'rejected' && !withdrawn && <p className="notice">{t('Rejected: {reason}', { reason: action.review_reason || t('No reason given.') })}</p>}
    {action.status === 'draft' && <p className="muted">{t('Works for you and your testers. Send it for review to use it with everyone.')}</p>}
    {!withdrawn && action.status !== 'draft' && <ReviewState status={action.status} submitted={action.submitted_at} reviewed={action.reviewed_at} />}
    {withdrawn && action.withdrawn_at && <p className="muted">{t('Decided {date}.', { date: formatDate(action.withdrawn_at) })}</p>}
    {withdrawn && <p className="notice">{t('Withdrawn: {reason}', { reason: action.review_reason || t('No reason given.') })} {t('This is final, and the code cannot be used again.')}</p>}
    {action.status === 'approved' && <p className="muted">{t('Approved actions cannot change. If one is withdrawn, that is final and its code cannot be used again.')}</p>}
    {action.status !== 'approved' && !withdrawn && <div className="actions-row">
      <Button disabled={busy} onClick={edit}>{t('Edit')}</Button>
      {action.status !== 'pending' && <Button variant="primary" disabled={busy} onClick={submit}>{t('Submit for review')}</Button>}
    </div>}
  </li>
}

function ActionForm({ action, needsSlug, busy, error, save, cancel }: {
  action?: AppAction; needsSlug: boolean; busy: boolean; error: string; save: (input: ActionInput) => void; cancel: () => void
}) {
  const t = useT()
  const [input, setInput] = useState<ActionInput>(() => ({
    ...(needsSlug ? { slug: '' } : {}), name: action?.name ?? '', sensitive: action?.sensitive ?? false,
    titles: { ...blank(), ...action?.titles }, descriptions: { ...blank(), ...action?.descriptions },
  }))
  const [invalid, setInvalid] = useState('')
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const problem = validateAction(input)
    setInvalid(problem)
    if (!problem) save(input)
  }
  return <form className="form action-form" onSubmit={submit} noValidate>
    <h3>{action ? t('Edit action') : t('New action')}</h3>
    {needsSlug && <label>{t('App short name')}<input value={input.slug} maxLength={32} placeholder="rooms" autoCapitalize="none" spellCheck={false} onChange={event => setInput({ ...input, slug: event.target.value })} />
      <small>{t('Part of every permission name. You cannot change it later.')}</small></label>}
    {!action && <label>{t('Action code')}<input value={input.name} maxLength={32} placeholder="book-room" autoCapitalize="none" spellCheck={false} onChange={event => setInput({ ...input, name: event.target.value })} /></label>}
    {languages.map((language, index) => <fieldset key={language}><legend>{localeNames[language]}</legend>
      <label>{t('Action name')}<input maxLength={80} lang={language} placeholder={index === 0 ? 'book a room' : undefined} value={input.titles[language]} onChange={event => setInput({ ...input, titles: { ...input.titles, [language]: event.target.value } })} /></label>
      <label>{t('What it does')}<textarea rows={2} maxLength={300} lang={language} placeholder={index === 0 ? 'Book a meeting room in your name.' : undefined} value={input.descriptions[language]} onChange={event => setInput({ ...input, descriptions: { ...input.descriptions, [language]: event.target.value } })} /></label>
    </fieldset>)}
    <Checkbox checked={input.sensitive} onChange={event => setInput({ ...input, sensitive: event.target.checked })}>
      {t('Sensitive')}<small>{t('Tick it if the action spends, books or sends something, or shows private data.')}</small></Checkbox>
    <ErrorMessage>{t(invalid || error)}</ErrorMessage>
    <div className="actions-row"><Button onClick={cancel}>{t('Cancel')}</Button><Button type="submit" variant="primary" disabled={busy}>{busy ? t('Working…') : t('Save action')}</Button></div>
  </form>
}

export function AppActions({ appId, account }: { appId: string; account: string }) {
  const t = useT()
  const { data, error, reload } = useResource(useCallback(() => listActions(appId, account), [appId, account]))
  const [editing, setEditing] = useState<AppAction | 'new'>()
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState('')

  async function run(operation: () => Promise<unknown>) {
    setBusy(true)
    setFailure('')
    try {
      await operation()
      setEditing(undefined)
      reload()
    } catch (problem) {
      setFailure(errorText(problem))
    } finally {
      setBusy(false)
    }
  }
  const save = (input: ActionInput) => run(() => editing && editing !== 'new'
    ? updateAction(appId, editing.id, { titles: input.titles, descriptions: input.descriptions, sensitive: input.sensitive }, account)
    : createAction(appId, input, account))

  return <Panel title={t('Actions this app offers')} action={data && !editing && <Button icon={Plus} onClick={() => { setFailure(''); setEditing('new') }}>{t('New action')}</Button>}>
    <p className="muted">{t('Let other apps do something here for a student, for example book a room in your rooms app.')}</p>
    {!data ? <LoadState error={error} loading={t('Loading actions…')} retry={reload} />
      : editing ? <ActionForm key={editing === 'new' ? 'new' : editing.id} action={editing === 'new' ? undefined : editing} needsSlug={!data.slug} busy={busy} error={failure} save={input => { void save(input) }} cancel={() => setEditing(undefined)} />
        : data.items.length === 0 ? <Empty icon={Zap} title={t('No actions yet')}>{t('Add one, for example “Book a room”.')}</Empty>
          : <><ErrorMessage>{t(failure || error)}</ErrorMessage><ul className="item-list">{data.items.map(action => <ActionCard key={action.id} action={action} slug={data.slug ?? ''} busy={busy}
            edit={() => { setFailure(''); setEditing(action) }} submit={() => { void run(() => submitAction(appId, action.id, account)) }} />)}</ul></>}
  </Panel>
}
