import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, RequestError } from '../api'
import type { Save } from '../api'
import { errorText, fetchScopes, localized, scopeGroup } from '../api-platform'
import type { DeveloperApp, ScopeGroup, ScopeInfo } from '../api-platform'
import { applicationBody, applicationRequest, hostedDomain, maxReason, needsReason, refusedField, stepProblems, wizardSteps } from '../applications'
import type { ApplicationInput, Problem, Step } from '../applications'
import { Button, Checkbox, ErrorMessage, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { clearDraft, draftKey, readDraft, writeDraft } from './apps-draft'
import { appHref } from './apps-route'
import { LoadState, useResource } from './developer-ui'
import '../mini/mini.css'

const stepNames: Record<Step, string> = { basics: 'Basics', mini: 'Mini-app', addresses: 'Addresses', permissions: 'Permissions', review: 'Review' }
const groupNames: Record<ScopeGroup, string> = { about: 'About the student', actions: 'Actions for the student', through: 'Through other apps' }
const groups = Object.keys(groupNames) as ScopeGroup[]

/** The text under a wrong field; the field points at it with aria-describedby. */
function FieldError({ field, problems }: { field: string; problems: Problem[] }) {
  const t = useT()
  const problem = problems.find(item => item.field === field)
  return problem ? <span className="field-error" id={`error-${field}`}>{t(problem.message)}</span> : null
}
const wrong = (field: string, problems: Problem[]) => problems.some(problem => problem.field === field) ? { 'aria-invalid': true, 'aria-describedby': `error-${field}` } as const : {}

export function ScopePicker({ catalog, value, problems = [], change }: {
  catalog: ScopeInfo[]
  value: Pick<ApplicationInput, 'scopes' | 'scope_reasons'>
  problems?: Problem[]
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
              <textarea name={'reason:' + scope.id} rows={2} required maxLength={maxReason} {...wrong('reason:' + scope.id, problems)} value={value.scope_reasons[scope.id] ?? ''} onChange={event => change({
                scopes: value.scopes, scope_reasons: { ...value.scope_reasons, [scope.id]: event.target.value },
              })} />
              <FieldError field={'reason:' + scope.id} problems={problems} />
            </label>}
          </div>
        })}
      </fieldset>
    })}
    {unknown.map(id => <div key={id} className="scope-item unavailable"><span><code>{id}</code> {t('is no longer available.')}</span>
      <Button onClick={() => change({ scopes: value.scopes.filter(item => item !== id), scope_reasons: value.scope_reasons })}>{t('Remove')}</Button></div>)}
  </div>
}

export function MiniSource({ value, change }: { value: 'hosted' | 'external'; change: (value: 'hosted' | 'external') => void }) {
  const t = useT()
  return <fieldset className="mini-choice"><legend>{t('Where the app runs')}</legend>
    {([['hosted', 'Hosted by 21ID', 'Upload with the CLI. No server of your own.'], ['external', 'My own address', 'Your server, your https address.']] as const).map(([source, title, detail]) =>
      <label key={source}><input type="radio" name="source" value={source} checked={value === source} onChange={() => change(source)} /><span><strong>{t(title)}</strong><small>{t(detail)}</small></span></label>)}
  </fieldset>
}

/** What the student sees: required items are ticked, everything optional starts unticked.
    With a mini-app every declared permission is required until its manager says otherwise. */
export function ConsentPreview({ input, catalog, mini }: { mini?: boolean; input: Pick<ApplicationInput, 'name' | 'domain' | 'scopes' | 'scope_reasons' | 'privacy_url' | 'tos_url'>; catalog: ScopeInfo[] }) {
  const t = useT()
  const { locale } = useLocale()
  const app = input.name.trim() || t('Your app')
  const selected = catalog.filter(scope => scope.locked || input.scopes.includes(scope.id))
  const own = selected.filter(scope => !scope.provider)
  const through = selected.filter(scope => scope.provider)
  const required = (scope: ScopeInfo) => scope.locked || Boolean(mini && !scope.provider)
  const row = (scope: ScopeInfo, text: string) => <li key={scope.id}>
    <span className="preview-box" data-checked={required(scope) || undefined} aria-hidden />
    <span><span className="scope-title">{text}{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</span>
      <small>{required(scope) ? t('Required') : t('Optional, off by default')}</small>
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
    login_url: app?.login_url ?? '', mini: null,
  }
}

const wantedStep = () => new URLSearchParams(location.search).get('step')

/** The step lives in the address and the draft in the tab, so Back, Forward and a reload lose nothing. */
export function ApplicationForm({ app, account, save, busy, error }: { app?: DeveloperApp; account: string; save: Save; busy: boolean; error: string }) {
  const t = useT()
  const catalog = useResource(fetchScopes)
  const [initial] = useState(() => initialInput(app))
  const key = draftKey(account, app?.id)
  const [input, setInput] = useState(() => readDraft(key, initial) ?? initial)
  const [restored, setRestored] = useState(() => input !== initial)
  const [wanted, setWanted] = useState(wantedStep)
  const [formError, setFormError] = useState('')
  const [problems, setProblems] = useState<Problem[]>([])
  const form = useRef<HTMLFormElement>(null)
  const focusField = useRef('')
  const finished = useRef(false)
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => { if (!finished.current) writeDraft(key, initial, input) }, [key, initial, input])
  useEffect(() => {
    const moved = () => { setWanted(wantedStep()); setProblems([]); setFormError('') }
    // The browser may bring back this page as it was when the request was sent.
    const shown = (event: PageTransitionEvent) => { if (event.persisted && finished.current) location.reload() }
    window.addEventListener('popstate', moved)
    window.addEventListener('pageshow', shown)
    return () => { window.removeEventListener('popstate', moved); window.removeEventListener('pageshow', shown) }
  }, [])

  const rows = catalog.data
  const locked = (rows ?? []).filter(scope => scope.locked && !input.scopes.includes(scope.id)).map(scope => scope.id)
  const body = applicationBody({ ...input, scopes: [...locked, ...input.scopes] })
  const steps = wizardSteps(input)
  // An address can name any step; the form opens it only when everything before it is filled in.
  const asked = Math.max(0, steps.findIndex(step => step === wanted))
  const unfinished = rows ? steps.findIndex(step => step !== 'review' && stepProblems(step, body, rows).length > 0) : -1
  const position = unfinished < 0 ? asked : Math.min(asked, unfinished)
  const current = steps[position]!
  const ready = Boolean(rows)

  useEffect(() => {
    if (ready && wantedStep() !== current) history.replaceState(history.state, '', `?step=${current}`)
  }, [ready, current])
  const opened = useRef('')
  useEffect(() => {
    if (!ready) return
    if (opened.current && opened.current !== current) form.current?.closest('.panel')?.scrollIntoView?.({ block: 'start' })
    opened.current = current
  }, [ready, current])
  useEffect(() => {
    const field = focusField.current && form.current?.elements.namedItem(focusField.current)
    focusField.current = ''
    if (field instanceof HTMLElement) field.focus()
  })

  function open(step: Step) {
    history.pushState({ wizardFrom: current }, '', `?step=${step}`)
    setWanted(step)
  }
  function back() {
    setFormError('')
    setProblems([])
    const previous = steps[position - 1]!
    if (history.state?.wizardFrom === previous) history.back()
    else open(previous)
  }
  const patch = (change: Partial<ApplicationInput>, ...fields: string[]) => {
    setInput(previous => ({ ...previous, ...change }))
    setFormError('')
    setProblems(previous => previous.filter(problem => !fields.includes(problem.field)))
  }
  const text = (field: 'name' | 'url' | 'domain' | 'redirect_uri' | 'privacy_url' | 'tos_url' | 'subdomain' | 'login_url', label: string, extra: { placeholder?: string; maxLength: number; type?: string; required?: boolean; hint?: string }) => {
    const { hint, required = true, ...props } = extra
    return <label>{t(label)}<input name={field} value={input[field]} required={required} autoCapitalize={field === 'name' ? undefined : 'none'} onChange={event => patch({ [field]: event.target.value }, field)} {...props} {...wrong(field, problems)} />
      {hint && <small>{hint}</small>}<FieldError field={field} problems={problems} /></label>
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting || !rows) return
    const found = stepProblems(current, body, rows)
    setProblems(found)
    // On the review step the wrong field is on another step, so its message is shown here.
    setFormError(found.find(problem => !problem.field || current === 'review')?.message ?? '')
    if (found.length) {
      focusField.current = found[0].field
      return
    }
    if (current !== 'review') return open(steps[position + 1]!)
    setSubmitting(true)
    if (app) {
      if (await save(`/apps/${encodeURIComponent(app.id)}`, 'PUT', applicationRequest(body))) leave(appHref(app.id))
      else setSubmitting(false)
      return
    }
    try {
      const created = await api<DeveloperApp>('/apps', 'POST', applicationRequest(body), account)
      leave(`${appHref(created.id)}#created`)
    } catch (failure) {
      const message = errorText(failure)
      const at = refusedField(failure instanceof RequestError ? failure.code : undefined)
      if (at && steps.includes(at.step)) {
        open(at.step)
        setProblems([{ field: at.field, message }])
        focusField.current = at.field
      } else setFormError(message)
      setSubmitting(false)
    }
  }
  function leave(target: string) {
    finished.current = true
    clearDraft(key)
    location.assign(target)
  }

  if (!rows) return <Panel><LoadState error={catalog.error} loading={t('Loading permissions…')} retry={catalog.reload} /></Panel>
  const { mini } = input
  const hosted = hostedDomain(body)
  const setMini = (change: Partial<NonNullable<typeof mini>>, field: string) => { if (mini) patch({ mini: { ...mini, ...change } }, field) }
  return <div className="developer-layout">
    <Panel className="application-form">
      <ol className="wizard-steps">{steps.map((name, index) => <li key={name} aria-current={index === position ? 'step' : undefined} data-done={index < position || undefined}>
        <span>{index + 1}</span><span className="wizard-label">{t(stepNames[name])}</span></li>)}</ol>
      {restored && <p className="wizard-restored" role="status">{t('Your unfinished request is back.')} <button type="button" className="text-button" onClick={() => { setInput(initial); setRestored(false); setProblems([]) }}>{t('Start over')}</button></p>}
      <form ref={form} className="form" onSubmit={submit} noValidate>
        {current === 'basics' && <>
          {text('name', 'App name', { maxLength: 80 })}
          <label>{t('Description')}<textarea name="description" rows={4} required maxLength={2000} value={input.description} onChange={event => patch({ description: event.target.value }, 'description')} {...wrong('description', problems)} /><FieldError field="description" problems={problems} /></label>
          {!app && <Checkbox checked={Boolean(mini)} onChange={event => patch({ mini: event.target.checked ? { source: 'hosted', slug: '', url: '', submit: true } : null })}>
            {t('Create a mini-app with it')}<small>{t('It opens inside 21ID. You can also add one later.')}</small></Checkbox>}
          {!hosted && <Checkbox checked={input.hosting} onChange={event => patch({ hosting: event.target.checked })}>{t('Request hosting')}</Checkbox>}
          {!hosted && input.hosting && text('subdomain', 'Requested subdomain', { maxLength: 63, placeholder: 'project-name', required: false })}
          <Checkbox checked={input.client_type === 'confidential'} onChange={event => patch({ client_type: event.target.checked ? 'confidential' : 'public' })}>
            {t('This app has its own server')}<small>{t('It gets a client secret. Leave off for browser and mobile apps.')}</small></Checkbox>
          <Checkbox checked={input.device_flow} onChange={event => patch({ device_flow: event.target.checked })}>
            {t('Sign in on devices without a browser')}<small>{t('For kiosks, TVs and command line tools: the student enters a short code on their phone.')}</small></Checkbox>
        </>}
        {current === 'mini' && mini && <>
          <MiniSource value={mini.source} change={source => setMini({ source }, 'mini_url')} />
          <label>{t('Short name (slug)')}<input name="slug" required maxLength={40} autoCapitalize="none" spellCheck={false} placeholder="rooms" value={mini.slug} onChange={event => setMini({ slug: event.target.value }, 'slug')} {...wrong('slug', problems)} />
            <small>{hosted ? t('Your app will live at {address}', { address: hosted }) : t('Used in the link {address}', { address: `/mini/${mini.slug || 'name'}` })}</small>
            <FieldError field="slug" problems={problems} /></label>
          {mini.source === 'external' && <label>{t('App address')}<input name="mini_url" type="url" required maxLength={1024} placeholder="https://example.org" autoCapitalize="none" value={mini.url} onChange={event => setMini({ url: event.target.value }, 'mini_url')} {...wrong('mini_url', problems)} /><FieldError field="mini_url" problems={problems} /></label>}
          <Checkbox checked={mini.submit} onChange={event => setMini({ submit: event.target.checked }, '')}>
            {t('Send the mini-app for review too')}<small>{t('Leave off to keep it as a draft and send it later. The app itself is always reviewed.')}</small></Checkbox>
        </>}
        {current === 'addresses' && <>
          {hosted ? <p className="muted">{t('21ID hosts the mini-app at {address}, so there are no addresses to enter. Only the two policy links are needed.', { address: hosted })}</p> : <>
            {text('url', 'Website URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org' })}
            <div className="field-grid">
              {text('domain', 'Domain', { maxLength: 253, placeholder: 'example.org' })}
              {text('redirect_uri', 'Callback URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org/callback' })}
            </div>
            {text('login_url', 'Sign-in page (optional)', { maxLength: 500, type: 'url', placeholder: 'https://example.org/login', required: false, hint: t('The page of your app that starts sign-in with 21ID. The app directory opens it, so students are signed in with one tap.') })}
          </>}
          {text('privacy_url', 'Privacy policy URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org/privacy' })}
          {text('tos_url', 'Terms of use URL', { maxLength: 1024, type: 'url', placeholder: 'https://example.org/terms' })}
        </>}
        {current === 'permissions' && <>
          <p className="muted">{mini ? t('The mini-app gets the same list, and students accept it as a whole. In its tab you can change it and let students decline single permissions.') : t('Ask only for what your app needs. Students can refuse optional permissions.')}</p>
          <ScopePicker catalog={rows} value={input} problems={problems} change={next => { setInput(previous => ({ ...previous, ...next })); setProblems([]); setFormError('') }} />
        </>}
        {current === 'review' && <dl className="facts">
          {([['App name', input.name], ['Description', input.description],
            ...(mini ? [['Mini-app', hosted ?? body.mini!.url], ['Short name (slug)', body.mini!.slug], ['Mini-app review', mini.submit ? t('Sent together with the app') : t('Later, kept as a draft')]] as const : []),
            ...(hosted ? [] : [['Website URL', input.url], ['Callback URL', input.redirect_uri], ...(input.login_url ? [['Sign-in page', input.login_url]] as const : [])] as const),
            ['Privacy policy URL', input.privacy_url], ['Terms of use URL', input.tos_url],
            ['App type', input.client_type === 'confidential' ? t('Server app') : t('Browser or mobile app')], ['Device sign-in', input.device_flow ? t('Yes') : t('No')], ['Permissions', String(body.scopes.length)]] as const)
            .map(([label, value]) => <div key={label}><dt>{t(label)}</dt><dd>{value}</dd></div>)}
        </dl>}
        <ErrorMessage>{formError || error}</ErrorMessage>
        <div className="actions-row">
          {position > 0 && <Button onClick={back}>{t('Back')}</Button>}
          <Button type="submit" variant="primary" disabled={busy || submitting}>{current !== 'review' ? t('Continue') : busy || submitting ? t('Submitting…') : app ? t('Save changes') : t('Submit for review')}</Button>
        </div>
      </form>
    </Panel>
    <ConsentPreview input={{ ...input, domain: hosted ?? input.domain }} catalog={rows} mini={Boolean(mini ?? app?.mini)} />
  </div>
}
