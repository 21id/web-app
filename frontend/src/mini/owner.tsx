import { useCallback, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, RequestError } from '../api'
import { Button, Checkbox, Dialog, Panel, Switch } from '../components/ui'
import { ReviewState } from '../components/review-state'
import { MiniSource } from '../pages/developer-form'
import { CopyButton, LoadState, useResource } from '../pages/developer-ui'
import { useAction, useResource as useLoaded, when } from '../pages/admin/shared'
import { useLocale, useT } from '../i18n'
import type { MiniDomain, MiniSettings } from './api'
import { WidgetOwner } from '../widgets/owner'
import { ownAppAi } from '../api-ai'
import type { AiAppData } from '../api-ai'
import { AiUsage } from '../components/ai-usage'
import { Hosting } from './hosting'
import { OwnFiles } from '../pages/admin/app-files'
import './mini.css'

const statusNames = { draft: 'Draft', pending: 'Pending review', approved: 'Approved', rejected: 'Rejected' }
const domainNames = { pending: 'Waiting for DNS', verified: 'Verified', failing: 'Failing' }
const domainErrors = { domain_taken: 'This domain is already in use.', txt_missing: 'The TXT record was not found yet.', dns_mismatch: 'The domain does not point to the apps server yet.' }
const noReason = ['openid', 'profile']
const slugErrors = ['slug_taken', 'slug_reserved', 'invalid_slug', 'slug_limit', 'slug_required']

function SettingsForm({ id, account, settings, saved }: { id: string; account: string; settings: MiniSettings; saved: (next: MiniSettings) => void }) {
  const t = useT()
  const mini = settings.mini
  // A pending change is what the owner is working on.
  const draft = mini?.change ?? mini
  const [source, setSource] = useState(draft?.source ?? 'hosted')
  const [url, setUrl] = useState(draft?.source === 'external' ? draft.url ?? '' : '')
  const [slug, setSlug] = useState(draft?.slug ?? '')
  const [scopes, setScopes] = useState(draft?.scopes ?? ['openid', 'profile'])
  const [reasons, setReasons] = useState<Record<string, string>>(draft?.scope_reasons ?? {})
  const [optional, setOptional] = useState(draft?.optional_scopes ?? [])
  const [refusedSlug, setRefusedSlug] = useState('')
  const slugField = useRef<HTMLInputElement>(null)
  const state = useAction()
  const base = `/apps/${encodeURIComponent(id)}/mini`
  const slugRefused = state.error instanceof RequestError && slugErrors.includes(state.error.code ?? '') ? state.error.message : ''
  const slugError = slug === refusedSlug ? slugRefused : ''

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const body = {
      source, slug: slug.trim().toLowerCase(), scopes, optional_scopes: optional.filter(scope => scopes.includes(scope)), ...(source === 'external' ? { url: url.trim() } : {}),
      scope_reasons: Object.fromEntries(scopes.filter(scope => !noReason.includes(scope)).map(scope => [scope, (reasons[scope] ?? '').trim()])),
    }
    setRefusedSlug(slug)
    void state.run(async () => saved(await api<MiniSettings>(base, 'PUT', body, account)))
  }

  useEffect(() => { if (slugError) slugField.current?.focus() }, [slugError])

  return <>
    <Panel title={t('Mini-app settings')} action={mini && <span className="actions-row">
      <span className={`chip ${mini.status === 'approved' ? 'verified' : ''}`}>{mini.status === 'approved' ? t('Live') : t(statusNames[mini.status])}</span>
      {mini.change && <span className="chip sensitive">{t('Changes waiting for review')}</span>}
      <a className="button secondary" href={`/mini/${mini.slug}`}>{t('Open in 21ID')}</a>
    </span>}>
      {!mini && <p className="muted">{t('Put your app inside 21ID, where students can open it.')}</p>}
      {mini?.change && <p className="muted">{t('Students still use the live version. The form shows your changes.')}</p>}
      {mini?.status === 'approved' && !mini.change && mini.review_reason && <p className="notice">{t('Your changes were rejected: {reason}', { reason: mini.review_reason })}</p>}
      {mini?.status === 'rejected' && <p className="notice">{t('Rejected: {reason}', { reason: mini.review_reason || t('No reason given.') })}</p>}
      {mini?.hidden && <p className="notice">{t('Hidden by an administrator: {reason}', { reason: mini.hidden_reason || t('No reason given.') })}</p>}
      {mini && <ReviewState status={mini.change ? 'pending' : mini.status === 'approved' && mini.review_reason ? 'rejected' : mini.status} submitted={mini.submitted_at} reviewed={mini.reviewed_at} />}
      <form className="form" onSubmit={save}>
        <MiniSource value={source} change={setSource} />
        <label>{t('Short name (slug)')}<input ref={slugField} required value={slug} minLength={3} maxLength={40} pattern="[a-z0-9][a-z0-9\-]*[a-z0-9]" title={t('Use 3–40 lowercase letters, digits or hyphens.')} aria-invalid={slugError ? true : undefined} aria-describedby={slugError ? 'mini-slug-error' : undefined} autoCapitalize="none" spellCheck={false} onChange={event => setSlug(event.target.value)} />
          <small>{source === 'hosted' ? t('Your app will live at {address}', { address: `${slug || 'name'}.${settings.hosting_domain}` }) : t('Used in the link {address}', { address: `/mini/${slug || 'name'}` })}</small>
          {slugError && <span className="field-error" id="mini-slug-error" role="alert">{t(slugError)}</span>}</label>
        {source === 'external' && <label>{t('App address')}<input type="url" required pattern="https://.*" value={url} placeholder="https://example.org" onChange={event => setUrl(event.target.value)} /></label>}
        <fieldset className="mini-scopes"><legend>{t('Permissions')}</legend>
          <small>{t('Ask only for what the app uses. Students read your reasons before they allow access.')}</small>
          <small>{t('Every permission comes with the app, unless you let students decline it.')}</small>
          {settings.available_scopes.map(scope => {
            const checked = scopes.includes(scope.id)
            return <div key={scope.id} className="scope-item">
              <Checkbox checked={checked} disabled={scope.locked} onChange={() => setScopes(checked ? scopes.filter(item => item !== scope.id) : [...scopes, scope.id])}>
                <span className="scope-title">{scope.title}{scope.sensitive && <span className="chip sensitive">{t('Sensitive')}</span>}</span><small>{scope.description}</small></Checkbox>
              {checked && !noReason.includes(scope.id) && <label className="scope-reason">{t('Why does the app need “{name}”?', { name: scope.title })}
                <input required maxLength={300} value={reasons[scope.id] ?? ''} onChange={event => setReasons({ ...reasons, [scope.id]: event.target.value })} /></label>}
              {checked && !scope.locked && scope.id !== 's21:campus' && <div className="scope-optional"><span aria-hidden>{t('Students may decline it')}</span>
                <Switch on={optional.includes(scope.id)} label={t('Students may decline “{name}”', { name: scope.title })}
                  change={on => setOptional(on ? [...optional, scope.id] : optional.filter(item => item !== scope.id))} /></div>}
            </div>
          })}
          {!!settings.special_scopes.length && <p className="muted">{t('Granted by an administrator: {scopes}', { scopes: settings.special_scopes.join(', ') })}</p>}
        </fieldset>
        {mini?.status === 'approved' && <p className="muted">{t('The app stays live. Saved changes go to review.')}</p>}
        <div className="actions-row">
          <Button type="submit" variant="primary" disabled={state.busy}>{t('Save')}</Button>
          {mini && (mini.status === 'draft' || mini.status === 'rejected') && <Button disabled={state.busy}
            onClick={() => { void state.run(async () => saved(await api<MiniSettings>(`${base}/submit`, 'POST', undefined, account))) }}>{t('Submit for review')}</Button>}
        </div>
        {mini && (mini.status === 'draft' || mini.status === 'rejected') && <small>{t('Save first. Review uses the saved settings.')}</small>}
        {!slugRefused && state.notice}
      </form>
    </Panel>
  </>
}

function DnsRecord({ type, name, value }: { type: string; name: string; value: string }) {
  const t = useT()
  return <tr><th scope="row">{type}</th>
    <td data-label={t('Name')}><code>{name}</code><CopyButton value={name} label={t('Copy name')} /></td>
    <td data-label={t('Value')}><code>{value}</code><CopyButton value={value} label={t('Copy value')} /></td></tr>
}

function Domains({ id, account }: { id: string; account: string }) {
  const t = useT()
  const base = `/apps/${encodeURIComponent(id)}/domains`
  const resource = useLoaded<{ items: MiniDomain[] }>(base, account)
  const state = useAction()
  const [removing, setRemoving] = useState('')
  const run = async (work: () => Promise<unknown>) => { if (await state.run(work)) { resource.reload(); return true } return false }

  return <Panel title={t('Your own domains')}>
    <form className="form mini-inline" onSubmit={event => {
      event.preventDefault()
      const form = event.currentTarget
      const domain = String(new FormData(form).get('domain')).trim().toLowerCase()
      void run(() => api(base, 'POST', { domain }, account)).then(done => { if (done) form.reset() })
    }}>
      <label>{t('Domain')}<input name="domain" required placeholder="app.example.org" autoCapitalize="none" spellCheck={false} maxLength={253} /></label>
      <Button type="submit" disabled={state.busy}>{t('Add domain')}</Button>
    </form>
    {state.notice}
    {!resource.data ? <LoadState error={resource.error ? 'Request failed. Please try again.' : ''} loading={t('Loading…')} retry={resource.reload} />
      : resource.data.items.map(item => <section className="mini-domain" key={item.domain} aria-label={item.domain}>
        <div className="action-head"><h3>{item.domain}</h3><span className={`chip ${item.status === 'verified' ? 'verified' : item.status === 'failing' ? 'danger-chip' : ''}`}>{t(domainNames[item.status])}</span></div>
        {item.error && <p className="notice">{t(domainErrors[item.error])}</p>}
        {item.checked_at && <small>{t('Last checked {date}', { date: when(item.checked_at) })}</small>}
        {/* Records stay visible after verification: they must remain in DNS. */}
        <p className="muted">{t('Add these records at your DNS provider and keep them there.')}</p>
        <table className="mini-dns"><thead><tr><th scope="col">{t('Type')}</th><th scope="col">{t('Name')}</th><th scope="col">{t('Value')}</th></tr></thead><tbody>
          <DnsRecord type="TXT" name={item.txt_name} value={item.txt_value} />
          <DnsRecord type="CNAME" name={item.domain} value={item.cname_target} />
        </tbody></table>
        {!!item.a_records.length && <small>{t('For a root domain use A records instead of CNAME: {addresses}', { addresses: item.a_records.join(', ') })}</small>}
        <div className="actions-row">
          <Button disabled={state.busy} onClick={() => { void run(() => api(`${base}/${encodeURIComponent(item.domain)}/verify`, 'POST', undefined, account)) }}>{t('Check now')}</Button>
          <Button disabled={state.busy} onClick={() => setRemoving(item.domain)}>{t('Remove')}</Button>
        </div>
      </section>)}
    {removing && <Dialog title={t('Remove {name}?', { name: removing })} close={() => setRemoving('')}>
      <p className="muted">{t('The app stops answering on this domain.')}</p>
      <div className="dialog-actions"><Button onClick={() => setRemoving('')}>{t('Cancel')}</Button>
        <Button variant="danger" disabled={state.busy} onClick={() => { void run(() => api(`${base}/${encodeURIComponent(removing)}`, 'DELETE', undefined, account)).then(() => setRemoving('')) }}>{t('Remove')}</Button></div>
    </Dialog>}
  </Panel>
}

interface ApiLog { api: string; method: string; status: number | string; ms: number; at: string }

function ApiLogs({ id, account }: { id: string; account: string }) {
  const t = useT()
  const resource = useLoaded<{ items: ApiLog[] }>(`/apps/${encodeURIComponent(id)}/mini/api-logs`, account)
  return <Panel title={t('API calls')} action={<Button onClick={resource.reload}>{t('Refresh')}</Button>}>
    <p className="muted">{t('The latest 100 calls to 21ID and School 21.')}</p>
    {!resource.data ? <LoadState error={resource.error ? 'Request failed. Please try again.' : ''} loading={t('Loading…')} retry={resource.reload} />
      : resource.data.items.length ? <ul className="mini-logs" tabIndex={0}>{resource.data.items.map((row, index) => <li key={index}>
        <code>{row.api}.{row.method}</code><span>{row.status} · {row.ms} ms</span><small>{when(row.at)}</small></li>)}</ul>
        : <p className="muted">{t('No activity yet.')}</p>}
  </Panel>
}

function QuickStart({ appId }: { appId: string }) {
  const t = useT()
  const { locale } = useLocale()
  // From source until a release is out: these packages are not installed from a registry.
  const commands = `git clone https://github.com/21id/serverless\ncd serverless && bun install\ncd packages/cli && bun link\ncd ../../..\n21id login\n21id init my-app --app ${appId}\ncd my-app\n21id dev\n21id deploy`
  return <Panel title={t('CLI quick start')} action={<CopyButton value={commands} />}>
    <p className="muted">{t('Build, test and publish a hosted app from your computer.')}</p>
    <pre tabIndex={0}>{commands}</pre>
    <a className="button secondary" href={`https://docs.21id.uz/${locale === 'ru' ? 'ru' : 'en'}/cli-sdk/cli#install`} target="_blank" rel="noopener noreferrer">{t('Open the developer docs')}</a>
  </Panel>
}

/** Shown once the app asks for AI: what it used and what it may use. */
function AiUse({ id, account }: { id: string; account: string }) {
  const t = useT()
  const resource = useLoaded<AiAppData>(ownAppAi(id), account)
  const { data } = resource
  return <Panel title={t('AI')} action={<Button onClick={resource.reload}>{t('Refresh')}</Button>}>
    {!data ? <LoadState error={resource.error ? 'Request failed. Please try again.' : ''} loading={t('Loading…')} retry={resource.reload} /> : <>
      {!data.enabled ? <p className="notice">{t('An administrator turned AI off for this app.')}</p>
        : !data.available && <p className="notice">{t('AI is unavailable now. The app gets the answer ai_unavailable.')}</p>}
      <p className="muted">{t('An administrator sets these limits. After one is reached the app gets error 429 until the next day or month.')}</p>
      <AiUsage data={data} />
    </>}
  </Panel>
}

/** The mini-app tab of an app. */
export function MiniOwner({ id, account }: { id: string; account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const settings = useResource(useCallback(() => api<MiniSettings>(`/apps/${encodeURIComponent(id)}/mini?lang=${locale}`, 'GET', undefined, account), [id, account, locale]))
  const data = settings.data
  if (!data) return <Panel><LoadState error={settings.error} loading={t('Loading…')} retry={settings.reload} /></Panel>
  return <>
    <SettingsForm id={id} account={account} settings={data} saved={settings.setData} />
    {data.mini?.source === 'hosted' && <><QuickStart appId={id} /><Hosting id={id} account={account} /><OwnFiles id={id} account={account} /><Domains id={id} account={account} /></>}
    {data.mini && <><WidgetOwner id={id} account={account} />{data.mini.scopes.includes('ai:use') && <AiUse id={id} account={account} />}<ApiLogs id={id} account={account} /></>}
  </>
}
