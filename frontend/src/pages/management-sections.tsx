import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../api'
import type { Method } from '../api'
import { locales, useLocale, useT } from '../i18n'
import { useConfirm } from '../components/use-confirm'
import type { Locale } from '../i18n'
import { Button, Checkbox, ErrorMessage, Panel } from '../components/ui'

type GroupNames = Partial<Record<Locale, string>>
const nameLabels: Record<Locale, string> = { en: 'Name (English)', ru: 'Name (Russian)', uz: 'Name (Uzbek)', uz_new: 'Name (Uzbek, new alphabet)', tg: 'Name (Tajik)' }
type Grouping = { id: string; name: string; names?: GroupNames; kind: string; community_ids: string[] }
type CommunityGroups = { groups: Omit<Grouping, 'community_ids'>[]; selected: string[] }
type LinkRules = { campuses: string[]; tribes: string[]; waves: string[]; student_ids: string[]; nicknames: string[]; education: string[] }
type Link = { id: string; label: string; url: string | null; enabled: boolean; rules: LinkRules; expires_at: string | null; max_uses: number | null; uses: number }
type Job = { id: string; label: string; status: string; created_at: string; rules: LinkRules }
type Tribe = { campus: string; tribe: string; color: string; svg: string; logo?: string }
const split = (value: FormDataEntryValue | null) => [...new Set(String(value || '').split(/[,\n]/).map((v) => v.trim()).filter(Boolean))]

function useSection<T>(path: string, account: string) {
  const t = useT()
  const [record, setRecord] = useState<{ path: string; account: string; data: T }>()
  const data = record?.path === path && record.account === account ? record.data : undefined
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    let active = true
    setError('')
    void api<T>(path, 'GET', undefined, account).then((value) => { if (active) setRecord({ path, account, data: value }) }).catch((e: Error) => { if (active) setError(e.message) })
    return () => { active = false }
  }, [path, account, revision])
  const save = async (url: string, method: Method, body?: unknown) => {
    if (busy) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await api(url, method, body, account)
      setMessage(t('Saved'))
      setRevision((v) => v + 1)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return { data, busy, save, refresh: () => setRevision((v) => v + 1), notice: <><ErrorMessage>{error}</ErrorMessage>{message && <p role="status">{message}</p>}{!data && !error && <p role="status">{t('Loading…')}</p>}</> }
}
function values(event: FormEvent<HTMLFormElement>) { event.preventDefault(); return new FormData(event.currentTarget) }

export function GroupEditor({ row, communities, busy, save }: { row?: Grouping; communities: { id: string; title: string }[]; busy: boolean; save: (path: string, method: Method, body?: unknown) => Promise<void> }) {
  const t = useT()
  const confirm = useConfirm()
  const path = '/admin/community-groups'
  const editor = <form className={row ? 'form manage-block' : 'form'} onSubmit={(event) => {
    const form = values(event)
    const names = Object.fromEntries(locales.map((locale) => [locale, String(form.get('name_' + locale) || '').trim()]).filter(([, name]) => name))
    void save(path + (row ? '/' + encodeURIComponent(row.id) : ''), row ? 'PATCH' : 'POST', { name: form.get('name'), names, kind: form.get('kind'), community_ids: form.getAll('community_ids') })
  }}>
    {row && <h3>{row.name}</h3>}
    <label>{t('Name')}<input name="name" required maxLength={100} defaultValue={row?.name} /></label>
    {locales.map((locale) => <label key={locale}>{t(nameLabels[locale])}<input name={'name_' + locale} maxLength={100} defaultValue={row?.names?.[locale]} /></label>)}
    <label>{t('Type')}<select name="kind" defaultValue={row?.kind || 'project'}>{['project', 'campus', 'tribe', 'other'].map((kind) => <option key={kind} value={kind}>{t(kind)}</option>)}</select></label>
    <fieldset className="manage-community-options"><legend>{t('Communities')}</legend>{communities.length ? communities.map((community) => <Checkbox key={community.id} name="community_ids" value={community.id} defaultChecked={row?.community_ids.includes(community.id)}>{community.title}</Checkbox>) : <p className="muted">{t('No communities available.')}</p>}</fieldset>
    <div className="manage-actions"><Button type="submit" disabled={busy}>{t('Save grouping')}</Button>{row && <Button disabled={busy} onClick={() => { confirm.ask(t('Delete grouping “{name}”? Communities will not be deleted.', { name: row.name }), () => { void save(path + '/' + encodeURIComponent(row.id), 'DELETE') }) }}>{t('Delete grouping')}</Button>}</div>
    {confirm.dialog}
  </form>
  return row ? editor : <details className="manage-block"><summary>{t('New grouping')}</summary>{editor}</details>
}
/** Saving a grouping replaces its whole membership, so every community must be listed. */
function useAllCommunities(account: string) {
  const [rows, setRows] = useState<{ id: string; title: string }[]>()
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    void (async () => {
      const all: { id: string; title: string }[] = []
      let after: string | null = null
      do {
        const page: { rows: { id: string; title: string }[]; next: string | null } = await api(`/admin/communities?scope=global&limit=100${after ? '&after=' + encodeURIComponent(after) : ''}`, 'GET', undefined, account)
        all.push(...page.rows)
        after = page.next
      } while (after && active)
      if (active) setRows(all)
    })().catch((e: Error) => { if (active) setError(e.message) })
    return () => { active = false }
  }, [account])
  return { rows, error }
}
export function CommunityGroupings({ account }: { account: string }) {
  const t = useT()
  const state = useSection<Grouping[]>('/admin/community-groups', account)
  const communities = useAllCommunities(account)
  return <Panel title={t('Community groupings')}><p className="muted">{t('Organize communities by project, campus or tribe. Groupings do not grant access.')}</p>{state.notice}<ErrorMessage>{communities.error}</ErrorMessage>{state.data && communities.rows && <>{state.data.length === 0 && <p className="muted">{t('No groupings yet.')}</p>}{state.data.map((row) => <GroupEditor key={JSON.stringify(row)} row={row} communities={communities.rows!} busy={state.busy} save={state.save} />)}<GroupEditor communities={communities.rows} busy={state.busy} save={state.save} /></>}</Panel>
}
export function CommunityGroupAssignments({ account, community, scope }: { account: string; community: string; scope: 'global' | 'assigned' }) {
  const t = useT()
  const { locale } = useLocale()
  const path = '/admin/communities/' + encodeURIComponent(community) + '/groups?scope=' + scope
  const state = useSection<CommunityGroups>(path, account)
  return <section className="manage-block">
    <h3>{t('Community groupings')}</h3>
    <p className="muted">{t('Select precreated groupings for this community. Groupings do not grant access.')}</p>
    {state.notice}
    {state.data && <form key={JSON.stringify(state.data)} className="form" onSubmit={(event) => {
      const form = values(event)
      void state.save(path, 'PATCH', { group_ids: form.getAll('group_ids') })
    }}>
      <fieldset className="manage-community-options" disabled={state.busy}>
        <legend>{t('Community groupings')}</legend>
        {state.data.groups.length ? state.data.groups.map((group) => <Checkbox key={group.id} name="group_ids" value={group.id} defaultChecked={state.data!.selected.includes(group.id)}>{group.names?.[locale] || (locale === 'uz_new' && group.names?.uz) || group.name} · {t(group.kind)}</Checkbox>) : <p className="muted">{t('No groupings yet.')}</p>}
      </fieldset>
      <Button type="submit" disabled={state.busy}>{t('Save group assignments')}</Button>
    </form>}
  </section>
}
const ruleFields = [['campuses', 'Campus names'], ['waves', 'Wave names'], ['nicknames', 'Nicknames'], ['tribes', 'School API tribe IDs (not tribe names)'], ['student_ids', 'Student record IDs']] as const
const tracks = [['core', 'Core program'], ['intensive', 'Intensive']] as const
const jobStates: Record<string, string> = { pending: 'Waiting for the bot', processing: 'Being created', done: 'Created', failed: 'Failed' }
function readRules(form: FormData) {
  return { ...Object.fromEntries(ruleFields.map(([key]) => [key, split(form.get(key))])), education: form.getAll('education') }
}
function RuleFields({ rules }: { rules?: LinkRules }) {
  const t = useT()
  return <>
    {ruleFields.map(([key, label]) => <label key={key}>{t(label)}<textarea name={key} rows={2} defaultValue={rules?.[key]?.join('\n') || ''} placeholder={t('One value per line')} /></label>)}
    <fieldset className="manage-community-options"><legend>{t('Education type')}</legend>
      {tracks.map(([value, label]) => <Checkbox key={value} name="education" value={value} defaultChecked={rules?.education?.includes(value)}>{t(label)}</Checkbox>)}
    </fieldset>
  </>
}
function linkState(link: Link) {
  if (!link.enabled) return 'Revoked'
  if (link.expires_at && new Date(link.expires_at) <= new Date()) return 'Expired'
  if (link.max_uses && link.uses >= link.max_uses) return 'Used up'
  return 'Active'
}
export function CommunityJoinLinks({ account, community }: { account: string; community: string }) {
  const t = useT()
  const confirm = useConfirm()
  const path = '/admin/communities/' + encodeURIComponent(community) + '/join-links'
  const state = useSection<{ links: Link[]; jobs: Job[] }>(path, account)
  const [copied, setCopied] = useState('')
  const waiting = state.data?.jobs.filter((job) => job.status !== 'done') ?? []
  return <Panel title={t('Private join links')}>
    <p className="muted">{t('Share the 21ID address. The bot checks the student and only then shows the Telegram button. Once you create a link, the group admits people only through links made here.')}</p>
    {state.notice}
    <Button onClick={state.refresh} disabled={state.busy}>{t('Refresh link status')}</Button>
    {state.data && <>
      {state.data.links.length === 0 && <p className="muted">{t('No join links created yet.')}</p>}
      {state.data.links.map((link) => <div key={JSON.stringify(link)} className="manage-block">
        <h3>{link.label} <span className="chip">{t(linkState(link))}</span></h3>
        {link.url && <p className="manage-invite">{link.url}</p>}
        <p className="muted">
          {link.max_uses ? t('Used {uses} of {limit}', { uses: link.uses, limit: link.max_uses }) : t('No use limit')}
          {' · '}
          {link.expires_at ? t('Expires {date}', { date: new Date(link.expires_at).toLocaleString() }) : t('No expiry')}
        </p>
        <div className="manage-actions">
          {link.url && link.enabled && <Button onClick={() => void navigator.clipboard.writeText(link.url!).then(() => setCopied(link.id))}>{copied === link.id ? t('Copied') : t('Copy')}</Button>}
          {link.enabled && <Button variant="danger" disabled={state.busy} onClick={() => { confirm.ask(t('Revoke this link?'), () => { void state.save(path + '/' + encodeURIComponent(link.id), 'PATCH', { enabled: false }) }) }}>{t('Revoke link')}</Button>}
        </div>
        {link.enabled && <details><summary>{t('Who may join')}</summary>
          <form className="form" onSubmit={(event) => { const form = values(event); void state.save(path + '/' + encodeURIComponent(link.id), 'PATCH', { rules: readRules(form) }) }}>
            <RuleFields rules={link.rules} />
            <Button type="submit" disabled={state.busy}>{t('Save link rules')}</Button>
          </form>
        </details>}
      </div>)}
      <form className="form manage-block" onSubmit={(event) => { const form = values(event); void state.save(path, 'POST', { label: form.get('label'), expires_in_days: Number(form.get('days')) || null, max_uses: Number(form.get('uses')) || null, rules: readRules(form) }) }}>
        <h3>{t('Create a private link')}</h3>
        <label>{t('Label')}<input name="label" required maxLength={32} /></label>
        <label>{t('Valid for days (empty: no expiry)')}<input name="days" type="number" min={1} max={365} /></label>
        <label>{t('Use limit (empty: no limit)')}<input name="uses" type="number" min={1} max={100000} /></label>
        <p className="muted">{t('Leave a filter empty to allow everyone. A student must match every filled filter.')}</p>
        <RuleFields />
        <p className="muted">{t('Creation is queued for the Telegram bot. Refresh to check completion.')}</p>
        <Button type="submit" variant="primary" disabled={state.busy}>{t('Create link')}</Button>
      </form>
      {waiting.length > 0 && <><h3>{t('Creation requests')}</h3>{waiting.map((job) => <div className="manage-block" key={job.id}><strong>{job.label}</strong><span>{t(jobStates[job.status] || job.status)}</span><small>{new Date(job.created_at).toLocaleString()}</small></div>)}</>}
    </>}
    {confirm.dialog}
  </Panel>
}
export function TribeEditor({ row, campuses, busy, save }: { row?: Tribe; campuses: string[]; busy: boolean; save: (path: string, method: Method, body?: unknown) => Promise<void> }) {
  const t = useT()
  const editor = <form className={row ? 'form manage-block' : 'form'} onSubmit={(event) => { const form = values(event); void save('/admin/tribes', 'PATCH', { campus: form.get('campus'), tribe: form.get('tribe'), color: form.get('color'), svg: form.get('svg') }) }}>
    {row && <h3>{row.tribe + ' · ' + row.campus}</h3>}
    {row?.svg && <img className="manage-tribe-art" src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(row.svg)} alt={t('{tribe} artwork', { tribe: row.tribe })} />}
    <label>{t('Campus')}<select name="campus" required defaultValue={row?.campus || ''}><option value="" disabled>{t('Select campus')}</option>{campuses.map((campus) => <option key={campus} value={campus}>{campus}</option>)}</select></label>
    <label>{t('Tribe name')}<input name="tribe" required maxLength={80} defaultValue={row?.tribe} /></label>
    <label>{t('Color')}<input name="color" type="color" required defaultValue={row?.color || '#000000'} /></label>
    <label>{t('SVG artwork')}<textarea name="svg" maxLength={32768} defaultValue={row?.svg || ''} rows={5} spellCheck={false} /></label>
    <p className="muted">{t('SVG is validated on save and displayed as an image. Leave empty to clear custom artwork.')}</p><Button type="submit" disabled={busy}>{t('Save artwork')}</Button>
  </form>
  return row ? editor : <details className="manage-block"><summary>{t('Configure tribe artwork')}</summary>{editor}</details>
}
export function CampusTribes({ account }: { account: string }) {
  const t = useT()
  const state = useSection<{ campuses: string[]; tribes: Tribe[]; school_tribes: { campus: string; tribe_id: string; tribe: string }[]; school_tribes_truncated: boolean }>('/admin/tribes', account)
  return <Panel title={t('Campus tribes')}><p className="muted">{t('Membership is looked up automatically from School 21 when a verified student profile is loaded. Editing artwork never changes membership or access.')}</p>{state.notice}<Button onClick={state.refresh} disabled={state.busy}>{t('Refresh campus tribes')}</Button>{state.data && <>
    <h3>{t('School API tribe IDs (read-only)')}</h3>
    <p className="muted">{t('Recently verified School 21 labels, separate from manual artwork below. Copy the ID into join-link tribe rules. This list does not grant membership or access.')}</p>
    {state.data.school_tribes?.length ? <ul>{state.data.school_tribes.map((row) => <li key={row.campus + ':' + row.tribe_id}>{row.campus} · {row.tribe} · {t('School API ID:')} <code>{row.tribe_id}</code></li>)}</ul> : <p className="muted">{t('No fresh School API tribe IDs available. Expired records are not displayed.')}</p>}
    {state.data.school_tribes_truncated && <p className="muted">{t('Showing the first 200 campus/tribe IDs.')}</p>}
    <h3>{t('Manual artwork metadata')}</h3>
    {state.data.tribes.length ? state.data.tribes.map((row) => <TribeEditor key={JSON.stringify(row)} row={row} campuses={state.data!.campuses} busy={state.busy} save={state.save} />) : <p className="muted">{t('No tribe artwork configured.')}</p>}<TribeEditor campuses={state.data.campuses} busy={state.busy} save={state.save} /></>}</Panel>
}
