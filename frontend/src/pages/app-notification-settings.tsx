import { useCallback, useEffect, useState } from 'react'
import { MessageSquareText } from 'lucide-react'
import { api } from '../api'
import { errorText, messageLimits } from '../api-platform'
import { ReviewState } from '../components/review-state'
import { TemplateForm } from '../components/template-form'
import type { Scalar, TemplateContent } from '../components/template-form'
import { Button, ErrorMessage, Panel, Row, Switch } from '../components/ui'
import { useT } from '../i18n'
import { LoadState, useResource } from './developer-ui'

interface Template {
  id: string; app_id: string; app_name?: string; text: string; fields: Record<string, Scalar>; status: 'pending' | 'approved' | 'rejected' | 'revoked'
  created_at?: string | null; reviewed_at?: string | null; review_reason?: string | null; replaces?: string | null; created_by_admin?: boolean
}
const statusNames = { pending: 'Pending review', approved: 'Approved', rejected: 'Rejected', revoked: 'Approval withdrawn' }

function Limits({ appId, account }: { appId: string; account: string }) {
  const t = useT()
  const { data, error, reload } = useResource(useCallback(() => messageLimits(appId, account), [appId, account]))
  if (!data) return <LoadState error={error} loading={t('Loading limits…')} retry={reload} />
  return <dl className="facts">
    <div><dt>{t('Sent today by this app')}</dt><dd>{t('{used} of {limit}', { used: data.used_today, limit: data.limits.per_app })}</dd></div>
    <div><dt>{t('Per sender per day')}</dt><dd>{data.limits.per_sender}</dd></div>
    <div><dt>{t('Per recipient per day')}</dt><dd>{data.limits.per_recipient}</dd></div>
  </dl>
}

export function AppNotificationSettings({ appId, account }: { appId: string; account: string }) {
  const t = useT()
  /** The refused text being corrected; the review shows what changed in it. */
  const [corrected, setCorrected] = useState<Template>()
  const [templates, setTemplates] = useState<Template[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const path = `/apps/${encodeURIComponent(appId)}/notification-templates`
  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    void api<Template[]>(path, 'GET', undefined, account).then(rows => { if (active) setTemplates(rows) }).catch(error => { if (active) setError(errorText(error)) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [path, account, t])
  async function submit(content: TemplateContent) {
    setBusy(true)
    setError('')
    try {
      const row = await api<Template>(path, 'POST', { ...content, ...(corrected && { replaces: corrected.id }) }, account)
      setTemplates(previous => [row, ...previous])
      setCorrected(undefined)
      return true
    } catch (error) {
      setError(errorText(error))
      return false
    } finally {
      setBusy(false)
    }
  }
  return <Panel title={t('Application notifications')}>
    <p className="muted">{t('Submit plain-text templates for administrator approval. Use literal placeholders such as {example}; each placeholder has a typed value. Templates cannot contain HTML or executable expressions.', { example: '{{event_name}}' })}</p>
    <Limits appId={appId} account={account} />
    <p className="muted">{t('Up to five templates can wait for review at once.')}</p>
    {corrected && <p className="notice" role="status">{t('You are correcting a refused text.')} <button type="button" className="text-button" onClick={() => setCorrected(undefined)}>{t('Write a new one instead')}</button></p>}
    <TemplateForm key={corrected?.id ?? 'new'} start={corrected} busy={busy} label={t('Submit for approval')} submit={submit} />
    <ErrorMessage>{t(error)}</ErrorMessage>
    <h3>{t('Submitted templates')}</h3>
    <Button disabled={loading || busy} onClick={async () => {
      setLoading(true)
      setError('')
      try { setTemplates(await api<Template[]>(path, 'GET', undefined, account)) } catch (error) { setError(errorText(error)) } finally { setLoading(false) }
    }}>{t('Refresh status')}</Button>
    {loading ? <p role="status">{t('Loading templates…')}</p> : templates.length === 0 ? <p className="muted">{t('No submitted templates.')}</p> : <ul className="item-list">{templates.map(template => <li key={template.id}>
      <span className={`chip ${template.status === 'approved' ? 'verified' : template.status === 'pending' ? '' : 'danger-chip'}`}>{t(statusNames[template.status])}</span>
      {template.created_by_admin && <span className="chip">{t('Written by an administrator')}</span>}
      <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{template.text}</pre>
      {(template.status === 'rejected' || template.status === 'revoked') && <p className="notice">{t(template.status === 'rejected' ? 'Rejected: {reason}' : 'Approval withdrawn: {reason}', { reason: template.review_reason || t('No reason given.') })}</p>}
      {template.status === 'approved' && template.review_reason && <p>{t('Reason')}: {template.review_reason}</p>}
      <ReviewState status={template.status} submitted={template.created_at} reviewed={template.reviewed_at} />
      {(template.status === 'rejected' || template.status === 'revoked') && <Button disabled={busy} onClick={() => setCorrected(template)}>{t('Correct and send again')}</Button>}
      <p>{t('Template UUID:')} <code>{template.id}</code></p>
    </li>)}</ul>}
    <p className="muted">{t('With the “send messages” permission, send as the signed-in student: {call} with their access token.', { call: 'POST /api/v1/messages' })}</p>
    <details><summary>{t('Calling the notification API')}</summary><p>{t('After approval, call the endpoint from your server with an active application bearer token. A student who turned app messages off gets nothing: the answer is recipient_refused. Reuse the same idempotency UUID when retrying the same notification.')}</p><pre tabIndex={0} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{`POST /api/app-notifications/send\nAuthorization: Bearer <APPLICATION_TOKEN>\nContent-Type: application/json\n\n${JSON.stringify({ template_id: templates.find(template => template.status === 'approved')?.id ?? '<APPROVED_TEMPLATE_UUID>', recipient: '<SCHOOL_LOGIN>', values: Object.fromEntries(Object.entries(templates.find(template => template.status === 'approved')?.fields ?? {}).map(([name, field]) => [name, field.type === 'boolean' ? false : field.type === 'string' ? '<VALUE>' : field.minimum])), idempotency_key: '<NEW_UUID>' }, null, 2)}`}</pre><p className="muted">{t('Accepted response: {response}. Acceptance does not guarantee delivery. The values object must exactly match the approved template’s typed fields.', { response: '{"status":"accepted"}' })}</p></details>
  </Panel>
}

export function AppMessagesPreference({ account }: { account: string }) {
  const t = useT()
  const [enabled, setEnabled] = useState<boolean>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    void api<{ app_messages: boolean }>('/app-notifications/preference', 'GET', undefined, account)
      .then(row => { if (active) setEnabled(row.app_messages) })
      .catch((reason: Error) => { if (active) setError(reason.message) })
    return () => { active = false }
  }, [account])
  async function change(app_messages: boolean) {
    setBusy(true)
    setError('')
    try {
      setEnabled((await api<{ app_messages: boolean }>('/app-notifications/preference', 'PATCH', { app_messages }, account)).app_messages)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return <Panel title={t('Messages from apps')}>
    <ul className="item-list"><Row icon={MessageSquareText} title={t('Let apps message me')} detail={t('Apps send you messages from reviewed templates through the 21ID bot. On by default.')}>
      <Switch label={t('Let apps message me')} on={enabled ?? false} disabled={enabled === undefined || busy} change={value => { void change(value) }} />
    </Row></ul>
    <ErrorMessage>{error}</ErrorMessage>
  </Panel>
}
