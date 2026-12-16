import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { api } from '../api'
import type { Method } from '../api'
import { Button, Checkbox, ErrorMessage, Panel } from '../components/ui'

type Grouping = { id: string; name: string; kind: string; community_ids: string[] }
type LinkRules = { campuses: string[]; tribes: string[]; waves: string[]; student_ids: string[] }
type Link = { id: string; label: string; invite_link: string; enabled: boolean; rules: LinkRules }
type Job = { id: string; label: string; status: string; created_at: string; rules: LinkRules }
type Tribe = { campus: string; tribe: string; color: string; svg: string; logo?: string }
const split = (value: FormDataEntryValue | null) => [...new Set(String(value || '').split(/[,\n]/).map((v) => v.trim()).filter(Boolean))]

function useSection<T>(path: string, account: string) {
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
      setMessage('Saved')
      setRevision((v) => v + 1)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return { data, busy, save, refresh: () => setRevision((v) => v + 1), notice: <><ErrorMessage>{error}</ErrorMessage>{message && <p role="status">{message}</p>}{!data && !error && <p role="status">Loading…</p>}</> }
}
function values(event: FormEvent<HTMLFormElement>) { event.preventDefault(); return new FormData(event.currentTarget) }

export function GroupEditor({ row, communities, busy, save }: { row?: Grouping; communities: { id: string; title: string }[]; busy: boolean; save: (path: string, method: Method, body?: unknown) => Promise<void> }) {
  const path = '/admin/community-groups'
  return <form className="form manage-block" onSubmit={(event) => {
    const form = values(event)
    void save(path + (row ? '/' + encodeURIComponent(row.id) : ''), row ? 'PATCH' : 'POST', { name: form.get('name'), kind: form.get('kind'), community_ids: form.getAll('community_ids') })
  }}>
    <h3>{row ? row.name : 'New grouping'}</h3>
    <label>Name<input name="name" required maxLength={100} defaultValue={row?.name} /></label>
    <label>Type<select name="kind" defaultValue={row?.kind || 'project'}>{['project', 'campus', 'tribe', 'other'].map((kind) => <option key={kind}>{kind}</option>)}</select></label>
    <fieldset className="manage-community-options"><legend>Communities</legend>{communities.length ? communities.map((community) => <Checkbox key={community.id} name="community_ids" value={community.id} defaultChecked={row?.community_ids.includes(community.id)}>{community.title}</Checkbox>) : <p className="muted">No communities available.</p>}</fieldset>
    <div className="manage-actions"><Button type="submit" disabled={busy}>Save grouping</Button>{row && <Button disabled={busy} onClick={() => { if (window.confirm('Delete grouping “' + row.name + '”? Communities will not be deleted.')) void save(path + '/' + encodeURIComponent(row.id), 'DELETE') }}>Delete grouping</Button>}</div>
  </form>
}
export function CommunityGroupings({ account }: { account: string }) {
  const state = useSection<Grouping[]>('/admin/community-groups', account)
  const communities = useSection<{ rows: { id: string; title: string }[] }>('/admin/communities?scope=global', account)
  return <Panel title="Community groupings"><p className="muted">Organize communities by project, campus or tribe. Groupings do not grant access.</p>{state.notice}{communities.notice}{state.data && communities.data && <>{state.data.length === 0 && <p className="muted">No groupings yet.</p>}{state.data.map((row) => <GroupEditor key={JSON.stringify(row)} row={row} communities={communities.data!.rows} busy={state.busy} save={state.save} />)}<GroupEditor communities={communities.data.rows} busy={state.busy} save={state.save} /></>}</Panel>
}
const ruleFields = [ ['campuses', 'Campus names'], ['tribes', 'School API tribe IDs (not tribe names)'], ['waves', 'Wave names'], ['student_ids', 'Student record IDs'] ] as const
function RuleFields({ rules }: { rules?: LinkRules }) {
  return <>{ruleFields.map(([key, label]) => <label key={key}>{label}<textarea name={key} defaultValue={rules?.[key].join('\n') || ''} placeholder="One value per line" /></label>)}</>
}
export function CommunityJoinLinks({ account, community }: { account: string; community: string }) {
  const path = '/admin/communities/' + encodeURIComponent(community) + '/join-links'
  const state = useSection<{ links: Link[]; jobs: Job[] }>(path, account)
  return <Panel title="Telegram join links"><p className="muted">Owner-only rules for each link. Empty rule lists impose no restriction for that field. Tribe IDs come from School 21, not editable artwork names.</p>{state.notice}<Button onClick={state.refresh} disabled={state.busy}>Refresh link status</Button>{state.data && <>
    {state.data.links.length === 0 && <p className="muted">No join links created yet.</p>}
    {state.data.links.map((link) => <form key={JSON.stringify(link)} className="form manage-block" onSubmit={(event) => { const form = values(event); void state.save(path + '/' + encodeURIComponent(link.id), 'PATCH', { rules: Object.fromEntries(ruleFields.map(([key]) => [key, split(form.get(key))])) }) }}><h3>{link.label}</h3><p className="chip">{link.enabled ? 'Enabled' : 'Disabled'}</p><p className="manage-invite">{link.invite_link}</p><RuleFields rules={link.rules} /><div className="manage-actions"><Button type="submit" disabled={state.busy}>Save link rules</Button>{link.enabled && <Button disabled={state.busy} onClick={() => { if (window.confirm('Disable this join link?')) void state.save(path + '/' + encodeURIComponent(link.id), 'PATCH', { enabled: false }) }}>Disable link</Button>}</div></form>)}
    <form className="form manage-block" onSubmit={(event) => { const form = values(event); void state.save(path, 'POST', { label: form.get('label'), rules: Object.fromEntries(ruleFields.map(([key]) => [key, split(form.get(key))])) }) }}><h3>Create Telegram link</h3><label>Label<input name="label" required maxLength={32} /></label><RuleFields /><p className="muted">Creation is queued for the Telegram bot. Refresh to check completion.</p><Button type="submit" disabled={state.busy}>Request join link</Button></form>
    <h3>Creation requests</h3>{state.data.jobs.length ? state.data.jobs.map((job) => <div className="manage-block" key={job.id}><strong>{job.label}</strong><span>{job.status}</span><small>{new Date(job.created_at).toLocaleString()}</small></div>) : <p className="muted">No creation requests.</p>}
  </>}</Panel>
}
export function TribeEditor({ row, campuses, busy, save }: { row?: Tribe; campuses: string[]; busy: boolean; save: (path: string, method: Method, body?: unknown) => Promise<void> }) {
  return <form className="form manage-block" onSubmit={(event) => { const form = values(event); void save('/admin/tribes', 'PATCH', { campus: form.get('campus'), tribe: form.get('tribe'), color: form.get('color'), svg: form.get('svg') }) }}>
    <h3>{row ? row.tribe + ' · ' + row.campus : 'Configure tribe artwork'}</h3>
    {row?.svg && <img className="manage-tribe-art" src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(row.svg)} alt={row.tribe + ' artwork'} />}
    <label>Campus<select name="campus" required defaultValue={row?.campus || ''}><option value="" disabled>Select campus</option>{campuses.map((campus) => <option key={campus}>{campus}</option>)}</select></label>
    <label>Tribe name<input name="tribe" required maxLength={80} defaultValue={row?.tribe} /></label>
    <label>Color<input name="color" type="color" required defaultValue={row?.color || '#000000'} /></label>
    <label>SVG artwork<textarea name="svg" maxLength={32768} defaultValue={row?.svg || ''} rows={5} spellCheck={false} /></label>
    <p className="muted">SVG is validated on save and displayed as an image. Leave empty to clear custom artwork.</p><Button type="submit" disabled={busy}>Save artwork</Button>
  </form>
}
export function CampusTribes({ account }: { account: string }) {
  const state = useSection<{ campuses: string[]; tribes: Tribe[]; school_tribes: { campus: string; tribe_id: string; tribe: string }[]; school_tribes_truncated: boolean }>('/admin/tribes', account)
  return <Panel title="Campus tribes"><p className="muted">Membership is looked up automatically from School 21 when a verified student profile is loaded. Editing artwork never changes membership or access.</p>{state.notice}<Button onClick={state.refresh} disabled={state.busy}>Refresh campus tribes</Button>{state.data && <>
    <h3>School API tribe IDs (read-only)</h3>
    <p className="muted">Recently verified School 21 labels, separate from manual artwork below. Copy the ID into join-link tribe rules. This list does not grant membership or access.</p>
    {state.data.school_tribes?.length ? <ul>{state.data.school_tribes.map((row) => <li key={row.campus + ':' + row.tribe_id}>{row.campus} · {row.tribe} · School API ID: <code>{row.tribe_id}</code></li>)}</ul> : <p className="muted">No fresh School API tribe IDs available. Expired records are not displayed.</p>}
    {state.data.school_tribes_truncated && <p className="muted">Showing the first 200 campus/tribe IDs.</p>}
    <h3>Manual artwork metadata</h3>
    {state.data.tribes.length ? state.data.tribes.map((row) => <TribeEditor key={JSON.stringify(row)} row={row} campuses={state.data!.campuses} busy={state.busy} save={state.save} />) : <p className="muted">No tribe artwork configured.</p>}<TribeEditor campuses={state.data.campuses} busy={state.busy} save={state.save} /></>}</Panel>
}
