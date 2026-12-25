import { useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../api'
import type { Save } from '../api'
import { errorText, fetchScopes, localized, scopeGroup } from '../api-platform'
import type { DeveloperApp, ScopeGroup, ScopeInfo } from '../api-platform'
import { applicationBody, maxReason, needsReason, steps, validateStep } from '../applications'
import type { ApplicationInput, Step } from '../applications'
import { Button, Checkbox, ErrorMessage, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { LoadState, useResource } from './developer-ui'

const stepNames: Record<Step, string> = { basics: 'Basics', addresses: 'Addresses', permissions: 'Permissions', review: 'Review' }
const groupNames: Record<ScopeGroup, string> = { about: 'About the student', actions: 'Actions for the student', through: 'Through other apps' }
const groups = Object.keys(groupNames) as ScopeGroup[]

export function ScopePicker({ catalog, value, change }: {
  catalog: ScopeInfo[]
  value: Pick<ApplicationInput, 'scopes' | 'scope_reasons'>
  change: (next: Pick<ApplicationInput, 'scopes' | 'scope_reasons'>) => void
}) {
  const t = useT()
  const { locale } = useLocale()
  const unknown = value.scopes.filter(id => !catalog.some(scope => scope.id === id))
  return <div className="stack">
    {groups.map(group => {
      const rows = catalog.filter(scope => scopeGroup(scope) === group)
      return <fieldset key={group} className="scope-group"><legend>{t(groupNames[group])}</legend>
        {rows.length === 0 && <p className="muted">{group === 'through' ? t('No apps offer actions yet.') : t('Nothing here yet.')}</p>}
        {rows.map(scope => {
          const checked = scope.locked || value.scopes.includes(scope.id)
          const title = localized(scope.titles, locale) || scope.id
          return <div key={scope.id} className="scope-item">
            <Checkbox checked={checked} disabled={scope.locked} onChange={event => change({
              scopes: event.target.checked ? [...value.scopes, scope.id] : value.scopes.filter(id => id !== scope.id),
              scope_reasons: value.scope_reasons,
            })}>
              <span className="scope-title">{title}{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}{scope.locked && <span className="chip">{t('Always included')}</span>}</span>
              <small>{localized(scope.descriptions, locale)}</small>
              {scope.provider && <small>{t('Through {provider}', { provider: scope.provider.name })}</small>}
              <small><code>{scope.id}</code></small>
            </Checkbox>
            {checked && needsReason(scope.id) && <label className="scope-reason">{t('Why do you need “{permission}”?', { permission: title })}
              <textarea rows={2} required maxLength={maxReason} value={value.scope_reasons[scope.id] ?? ''} onChange={event => change({
                scopes: value.scopes, scope_reasons: { ...value.scope_reasons, [scope.id]: event.target.value },
              })} />
            </label>}
          </div>
        })}
      </fieldset>
    })}
    {unknown.map(id => <div key={id} className="scope-item unavailable"><span><code>{id}</code> {t('is no longer available.')}</span>
      <Button onClick={() => change({ scopes: value.scopes.filter(item => item !== id), scope_reasons: value.scope_reasons })}>{t('Remove')}</Button></div>)}
  </div>
}

/** What the student sees: required items are ticked, everything optional starts unticked. */
export function ConsentPreview({ input, catalog }: { input: Pick<ApplicationInput, 'name' | 'domain' | 'scopes' | 'scope_reasons' | 'privacy_url' | 'tos_url'>; catalog: ScopeInfo[] }) {
  const t = useT()
  const { locale } = useLocale()
  const app = input.name.trim() || t('Your app')
  const selected = catalog.filter(scope => scope.locked || input.scopes.includes(scope.id))
  const own = selected.filter(scope => !scope.provider)
  const through = selected.filter(scope => scope.provider)
  const row = (scope: ScopeInfo, text: string) => <li key={scope.id}>
    <span className="preview-box" data-checked={scope.locked || undefined} aria-hidden />
    <span><span className="scope-title">{text}{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</span>
      <small>{scope.locked ? t('Required') : t('Optional, off by default')}</small>
      {input.scope_reasons[scope.id]?.trim() && needsReason(scope.id) && <small>{t('Why: {reason}', { reason: input.scope_reasons[scope.id] })}</small>}
    </span>
  </li>
  return <aside className="consent-preview" aria-label={t('Consent screen preview')}>
    <small>{t('Consent screen preview')}</small>
    <h3>{t('Sign in to {app}', { app })}</h3>
    <p className="muted">{input.domain.trim() || 'example.org'}</p>
    <ul>{own.map(scope => row(scope, localized(scope.titles, locale) || scope.id))}</ul>
    {through.length > 0 && <><strong>{t('Through other apps')}</strong>
      <ul>{through.map(scope => row(scope, t('{app} wants to {action} through {provider}', { app, action: localized(scope.titles, locale) || scope.id, provider: scope.provider!.name })))}</ul></>}
    {(input.privacy_url.startsWith('https://') || input.tos_url.startsWith('https://')) && <p className="muted">{t('Privacy policy')} · {t('Terms of use')}</p>}
  </aside>
}

function initialInput(app?: DeveloperApp): ApplicationInput {
  return {
    name: app?.name ?? '', description: app?.description ?? '', url: app?.url ?? '', domain: app?.domain ?? '', redirect_uri: app?.redirect_uri ?? '',
    scopes: app?.scopes ?? ['openid', 'profile'], hosting: app?.hosting ?? false, subdomain: app?.subdomain ?? '',
    privacy_url: app?.privacy_url ?? '', tos_url: app?.tos_url ?? '', scope_reasons: app?.scope_reasons ?? {},
    client_type: app?.client_type ?? 'public', device_flow: app?.device_flow ?? false,
  }
}

export function ApplicationForm({ app, account, save, busy, error }: { app?: DeveloperApp; account: string; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const catalog = useResource(fetchScopes)
  const [input, setInput] = useState(() => initialInput(app))
  const [step, setStep] = useState(0)
  const [formError, setFormError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const set = <K extends keyof ApplicationInput>(key: K, value: ApplicationInput[K]) => setInput(previous => ({ ...previous, [key]: value }))
  const current = steps[step]!
  const rows = catalog.data
  const text = (key: 'name' | 'url' | 'domain' | 'redirect_uri' | 'privacy_url' | 'tos_url' | 'subdomain', label: string, extra: { placeholder?: string; maxLength: number; type?: string; required?: boolean }) =>
    <label>{t(label)}<input name={key} value={input[key]} required={extra.required ?? true} autoCapitalize={key === 'name' ? undefined : 'none'} onChange={event => set(key, event.target.value)} {...extra} /></label>

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting || !rows) return
    const locked = rows.filter(scope => scope.locked && !input.scopes.includes(scope.id)).map(scope => scope.id)
    const body = applicationBody({ ...input, scopes: [...locked, ...input.scopes] })
    const invalid = validateStep(current, body, rows)
    setFormError(invalid ? t(invalid) : '')
    if (invalid) return
    if (current !== 'review') return setStep(step + 1)
    setSubmitting(true)
    if (app) {
      if (await save(`/apps/${encodeURIComponent(app.id)}`, 'PUT', body)) location.assign(`/apps/${encodeURIComponent(app.id)}`)
      else setSubmitting(false)
      return
    }
    try {
      const created = await api<DeveloperApp>('/apps', 'POST', body, account)
      location.assign(`/apps/${encodeURIComponent(created.id)}#created`)
    } catch (failure) {
      setFormError(t(errorText(failure)))
      setSubmitting(false)
    }
  }

  if (!rows) return <Panel><LoadState error={catalog.error} loading={t('Loading permissions…')} retry={catalog.reload} /></Panel>
  return <div className="developer-layout">
    <Panel className="application-form">
      <ol className="wizard-steps">{steps.map((name, index) => <li key={name} aria-current={index === step ? 'step' : undefined} data-done={index < step || undefined}>
        <span>{index + 1}</span>{t(stepNames[name])}</li>)}</ol>
      <form className="form" onSubmit={submit} noValidate>
        {current === 'basics' && <>
          {text('name', 'App name', { maxLength: 80 })}
          <label>{t('Description')}<textarea rows={4} required maxLength={2000} value={input.description} onChange={event => set('description', event.target.value)} /></label>
          <Checkbox checked={input.hosting} onChange={event => set('hosting', event.target.checked)}>{t('Request hosting')}</Checkbox>
          {input.hosting && text('subdomain', 'Requested subdomain', { maxLength: 63, placeholder: 'project-name', required: false })}
          <Checkbox checked={input.client_type === 'confidential'} onChange={event => set('client_type', event.target.checked ? 'confidential' : 'public')}>
            {t('This app has its own server')}<small>{t('It gets a client secret. Leave off for browser and mobile apps.')}</small></Checkbox>
          <Checkbox checked={input.device_flow} onChange={event => set('device_flow', event.target.checked)}>
            {t('Sign in on devices without a browser')}<small>{t('For kiosks, TVs and command line tools: the student enters a short code on their phone.')}</small></Checkbox>
        </>}
        {current === 'addresses' && <>
          {text('url', 'Website URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org' })}
          <div className="field-grid">
            {text('domain', 'Domain', { maxLength: 253, placeholder: 'example.org' })}
            {text('redirect_uri', 'Callback URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org/callback' })}
          </div>
          {text('privacy_url', 'Privacy policy URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org/privacy' })}
          {text('tos_url', 'Terms of use URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org/terms' })}
        </>}
        {current === 'permissions' && <>
          <p className="muted">{t('Ask only for what your app needs. Students can refuse optional permissions.')}</p>
          <ScopePicker catalog={rows} value={input} change={next => setInput(previous => ({ ...previous, ...next }))} />
        </>}
        {current === 'review' && <dl className="facts">
          {([['App name', input.name], ['Description', input.description], ['Website URL', input.url], ['Callback URL', input.redirect_uri], ['Privacy policy URL', input.privacy_url], ['Terms of use URL', input.tos_url],
            ['App type', input.client_type === 'confidential' ? t('Server app') : t('Browser or mobile app')], ['Device sign-in', input.device_flow ? t('Yes') : t('No')], ['Permissions', String(input.scopes.length)]] as const)
            .map(([label, value]) => <div key={label}><dt>{t(label)}</dt><dd>{value}</dd></div>)}
        </dl>}
        <ErrorMessage>{formError || (error && t(error))}</ErrorMessage>
        <div className="actions-row">
          {step > 0 && <Button onClick={() => { setFormError(''); setStep(step - 1) }}>{t('Back')}</Button>}
          <Button type="submit" variant="primary" disabled={busy || submitting}>{current !== 'review' ? t('Continue') : busy || submitting ? t('Submitting…') : app ? t('Save changes') : t('Submit for review')}</Button>
        </div>
      </form>
    </Panel>
    <ConsentPreview input={input} catalog={rows} />
  </div>
}
