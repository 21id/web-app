import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../api'
import { Button, Checkbox, ErrorMessage, Panel } from '../components/ui'
import { useT } from '../i18n'

type ScalarType = 'string' | 'integer' | 'number' | 'boolean'
type Scalar = { type: ScalarType; max_length: number; minimum: number; maximum: number }
type Template = { id: string; app_id: string; text: string; fields: Record<string, Scalar>; status: 'pending' | 'approved' | 'rejected' | 'revoked' }
const defaults = (): Scalar => ({ type: 'string', max_length: 200, minimum: -1000000, maximum: 1000000 })
const message = (error: unknown, fallback: string) => error instanceof Error ? error.message : fallback
const hasControlCharacters = (text: string) => {
  for (const character of text) {
    const codePoint = character.codePointAt(0)!
    if (codePoint < 32 && codePoint !== 10) return true
  }
  return false
}

export function AppNotificationSettings({ appId, account }: { appId: string; account: string }) {
  const t = useT()
  const [text, setText] = useState('')
  const [fields, setFields] = useState<Record<string, Scalar>>({})
  const [templates, setTemplates] = useState<Template[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [samples, setSamples] = useState<Record<string, string>>({})
  const names = [...new Set(Array.from(text.matchAll(/{{([A-Za-z_][A-Za-z0-9_]{0,39})}}/g), match => match[1]))]
  const path = `/apps/${encodeURIComponent(appId)}/notification-templates`
  const invalid = /[{}]/.test(text.replace(/{{([A-Za-z_][A-Za-z0-9_]{0,39})}}/g, '')) || hasControlCharacters(text) || names.length > 30
  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    void api<Template[]>(path, 'GET', undefined, account).then(rows => { if (active) setTemplates(rows) }).catch(error => { if (active) setError(message(error, t('Request failed. Please try again.'))) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [path, account, t])
  function update(name: string, patch: Partial<Scalar>) {
    setFields(previous => ({ ...previous, [name]: { ...(previous[name] ?? defaults()), ...patch } }))
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (invalid || busy) return
    setBusy(true)
    setError('')
    try {
      const row = await api<Template>(path, 'POST', { text, fields: Object.fromEntries(names.map(name => [name, fields[name] ?? defaults()])) }, account)
      setTemplates(previous => [row, ...previous])
      setText('')
      setFields({})
      setSamples({})
    } catch (error) { setError(message(error, t('Request failed. Please try again.'))) } finally { setBusy(false) }
  }
  return <Panel title={t('Application notifications')}>
    <p className="muted">{t('Submit plain-text templates for administrator approval. Use literal placeholders such as {example}; each placeholder has a typed value. Templates cannot contain HTML or executable expressions.', { example: '{{event_name}}' })}</p>
    <form className="form" onSubmit={submit}>
      <label>{t('Message template')}<textarea required maxLength={3000} rows={5} value={text} onChange={event => setText(event.target.value)} /></label>
      {names.map(name => {
        const field = fields[name] ?? defaults()
        return <fieldset key={name}><legend>{name}</legend><div className="field-grid">
          <label>{t('Value type')}<select value={field.type} onChange={event => update(name, { type: event.target.value as ScalarType })}>{(['string', 'integer', 'number', 'boolean'] as const).map(type => <option key={type}>{type}</option>)}</select></label>
          {field.type === 'string' && <label>{t('Maximum characters')}<input required type="number" min={1} max={1000} value={field.max_length} onChange={event => update(name, { max_length: event.target.valueAsNumber })} /></label>}
          {(field.type === 'integer' || field.type === 'number') && <><label>{t('Minimum')}<input required type="number" step="any" min={-1000000} max={field.maximum} value={field.minimum} onChange={event => update(name, { minimum: event.target.valueAsNumber })} /></label><label>{t('Maximum')}<input required type="number" step="any" min={field.minimum} max={1000000} value={field.maximum} onChange={event => update(name, { maximum: event.target.valueAsNumber })} /></label></>}
          <label>{t('Preview value')}{field.type === 'boolean' ? <select value={samples[name] ?? 'false'} onChange={event => setSamples(previous => ({ ...previous, [name]: event.target.value }))}><option>false</option><option>true</option></select> : <input type={field.type === 'string' ? 'text' : 'number'} step={field.type === 'integer' ? 1 : 'any'} maxLength={field.type === 'string' ? field.max_length : undefined} min={field.minimum} max={field.maximum} value={samples[name] ?? ''} onChange={event => setSamples(previous => ({ ...previous, [name]: event.target.value }))} />}</label>
        </div></fieldset>
      })}
      {text && <div><strong>{t('Plain-text preview')}</strong><pre tabIndex={0} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{text.replace(/{{([A-Za-z_][A-Za-z0-9_]{0,39})}}/g, (_, name: string) => samples[name] ?? (fields[name]?.type === 'boolean' ? 'false' : `[${name}]`))}</pre></div>}
      {invalid && <ErrorMessage>{t('Use only literal {placeholder} placeholders, no other braces or control characters, and at most 30 fields.', { placeholder: '{{identifier}}' })}</ErrorMessage>}
      <Button type="submit" variant="primary" disabled={busy || invalid}>{busy ? t('Submitting…') : t('Submit for approval')}</Button>
    </form>
    <ErrorMessage>{error}</ErrorMessage>
    <h3>{t('Submitted templates')}</h3>
    <Button disabled={loading || busy} onClick={async () => {
      setLoading(true)
      setError('')
      try { setTemplates(await api<Template[]>(path, 'GET', undefined, account)) } catch (error) { setError(message(error, t('Request failed. Please try again.'))) } finally { setLoading(false) }
    }}>{t('Refresh status')}</Button>
    {loading ? <p role="status">{t('Loading templates…')}</p> : templates.length === 0 ? <p className="muted">{t('No submitted templates.')}</p> : <ul className="item-list">{templates.map(template => <li key={template.id}><span className="chip">{t(template.status)}</span><p>{t('Template UUID:')} <code>{template.id}</code></p><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{template.text}</pre></li>)}</ul>}
    <details><summary>{t('Calling the notification API')}</summary><p>{t('After approval, call the endpoint from your server with an active application bearer token. Recipients must opt in to app invitations. Reuse the same idempotency UUID when retrying the same notification.')}</p><pre tabIndex={0} style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{`POST /api/app-notifications/send\nAuthorization: Bearer <APPLICATION_TOKEN>\nContent-Type: application/json\n\n${JSON.stringify({ template_id: templates.find(template => template.status === 'approved')?.id ?? '<APPROVED_TEMPLATE_UUID>', recipient: '<SCHOOL_LOGIN>', values: Object.fromEntries(Object.entries(templates.find(template => template.status === 'approved')?.fields ?? {}).map(([name, field]) => [name, field.type === 'boolean' ? false : field.type === 'string' ? '<VALUE>' : field.minimum])), idempotency_key: '<NEW_UUID>' }, null, 2)}`}</pre><p className="muted">{t('Accepted response: {response}. Acceptance does not guarantee delivery. The values object must exactly match the approved template’s typed fields.', { response: '{"status":"accepted"}' })}</p></details>
  </Panel>
}

export function AppInvitationPreference({ account }: { account: string }) {
  const t = useT()
  const [enabled, setEnabled] = useState<boolean>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setEnabled(undefined)
    setError('')
    void api<{ app_invites_opt_in: boolean }>('/app-notifications/preference', 'GET', undefined, account).then(row => { if (active) setEnabled(row.app_invites_opt_in) }).catch(error => { if (active) setError(message(error, t('Request failed. Please try again.'))) })
    return () => { active = false }
  }, [account, t])
  async function change(value: boolean) {
    setBusy(true)
    setError('')
    try { const row = await api<{ app_invites_opt_in: boolean }>('/app-notifications/preference', 'PATCH', { app_invites_opt_in: value }, account); setEnabled(row.app_invites_opt_in) } catch (error) { setError(message(error, t('Request failed. Please try again.'))) } finally { setBusy(false) }
  }
  return <Panel title={t('Application invitations')}><Checkbox checked={enabled ?? false} disabled={enabled === undefined || busy} onChange={event => void change(event.target.checked)}>{t('Allow student applications to send me reviewed invitations')}</Checkbox><p className="muted">{t('Optional. You can turn invitations off at any time.')}</p><ErrorMessage>{error}</ErrorMessage></Panel>
}

export function AppNotificationReview({ account }: { account: string }) {
  const t = useT()
  const [rows, setRows] = useState<Template[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setLoading(true)
    setError('')
    void Promise.all([
      api<Template[]>('/admin/notification-templates?status=pending', 'GET', undefined, account),
      api<Template[]>('/admin/notification-templates?status=approved', 'GET', undefined, account),
    ]).then(([pending, approved]) => { if (active) setRows([...pending, ...approved]) }).catch(error => { if (active) setError(message(error, t('Request failed. Please try again.'))) }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [account, t])
  async function decide(id: string, decision: 'approve' | 'reject' | 'revoke') {
    setBusy(true)
    setError('')
    try {
      const row = await api<Template>(`/admin/notification-templates/${encodeURIComponent(id)}/${decision}`, 'POST', {}, account)
      setRows(previous => previous.map(item => item.id === row.id ? row : item))
    } catch (error) { setError(message(error, t('Request failed. Please try again.'))) } finally { setBusy(false) }
  }
  return <Panel title={t('Application notification review')}><ErrorMessage>{error}</ErrorMessage>{loading ? <p role="status">{t('Loading review queue…')}</p> : rows.length === 0 ? <p className="muted">{t('No templates awaiting review.')}</p> : rows.map(row => <section key={row.id}><h3>{t('Template')} <code>{row.id}</code></h3><p>{t('Application:')} <code>{row.app_id}</code> · {t(row.status)}</p><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{row.text}</pre><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(row.fields, null, 2)}</pre>{row.status === 'pending' && <div className="actions"><Button disabled={busy} onClick={() => void decide(row.id, 'approve')}>{t('Approve')}</Button><Button disabled={busy} onClick={() => void decide(row.id, 'reject')}>{t('Reject')}</Button></div>}{row.status === 'approved' && <Button disabled={busy} onClick={() => void decide(row.id, 'revoke')}>{t('Revoke approval')}</Button>}</section>)}</Panel>
}
