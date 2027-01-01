import { useState } from 'react'
import type { FormEvent } from 'react'
import { MonitorSmartphone, Plus } from 'lucide-react'
import { api } from '../../api'
import { Button, Dialog, Empty, Panel } from '../../components/ui'
import { useConfirm } from '../../components/use-confirm'
import { useT } from '../../i18n'
import { Loaded, useAction, useResource, when } from './shared'
import { ScreenFaceSetting } from './screen-face'
import './terminals.css'

type Apps = Record<string, { release: number; config: unknown }>
type Terminal = { id: string; kind: string; name: string; campus: string; location: string; status: string; firmware?: string; last_seen?: string; online: boolean; cameras: string[]; apps: Apps }
type List = { items: Terminal[]; groups: { campus: string; location: string; apps: Apps }[]; app_names: Record<string, string> }
type Approved = { items: { id: string; name: string; releases: { number: number; kinds: string[]; config: unknown }[] }[] }
type Schema = { type?: string; title?: string; description?: string; enum?: (string | number)[]; items?: Schema; properties?: Record<string, Schema>; required?: string[] }
type Options = Record<string, { value: string | number; title: string }[]>
type Target = { terminal_id: string } | { campus: string; location: string }

const states: Record<string, string> = { new: 'Not paired', active: 'Paired', revoked: 'Revoked', cloned: 'Blocked: token used twice' }

export function Terminals({ account }: { account: string }) {
  const t = useT()
  const list = useResource<List>('/admin/terminals', account)
  const approved = useResource<Approved>('/admin/device-apps', account)
  const action = useAction(list.reload)
  const confirm = useConfirm()
  const [adding, setAdding] = useState(false)
  const [open, setOpen] = useState<string>()
  const [target, setTarget] = useState<Target>()
  const change = (work: () => Promise<unknown>) => action.run(async () => { await work(); list.reload() })
  const send = (path: string, method: 'POST' | 'DELETE' | 'PUT' | 'PATCH', body?: unknown) => change(() => api(path, method, body, account))

  return <div className="screens">
    <div className="actions"><Button variant="primary" icon={Plus} onClick={() => setAdding(true)}>{t('Add a screen')}</Button></div>
    {action.notice}
    <Loaded resource={list}>{data => {
      const names = (apps: Apps) => Object.entries(apps).map(([id, item]) => `${data.app_names[id] ?? id} #${item.release}`).join(', ')
      const places = [...new Set(data.items.map(item => `${item.campus}|${item.location}`))]
      const remove = (where: Target, apps: Apps) => Object.keys(apps).map(id => <Button key={id} disabled={action.busy}
        onClick={() => { void send('/admin/device-assignments/remove', 'POST', { app_id: id, ...where }) }}>{t('Remove {name}', { name: data.app_names[id] ?? id })}</Button>)
      return <>
        {!data.items.length && <Panel><Empty icon={MonitorSmartphone} title={t('No screens yet.')} /></Panel>}
        {places.map(place => {
          const [campus, location] = place.split('|')
          const group = data.groups.find(item => item.campus === campus && item.location === location)
          const wide = location ? data.groups.find(item => item.campus === campus && !item.location) : undefined
          return <Panel key={place} title={[campus, location].filter(Boolean).join(' · ')}
            action={<Button onClick={() => setTarget({ campus, location })}>{t('Assign an app to this place')}</Button>}>
            {group && names(group.apps) && <><p className="muted">{names(group.apps)}</p><div className="actions">{remove({ campus, location }, group.apps)}</div></>}
            {wide && names(wide.apps) && <p className="muted">{t('Whole campus: {apps}', { apps: names(wide.apps) })}</p>}
            <ul className="screen-list">{data.items.filter(item => item.campus === campus && item.location === location).map(item => <li key={item.id}>
              <button type="button" className="text-button" aria-expanded={open === item.id} onClick={() => setOpen(open === item.id ? undefined : item.id)}><MonitorSmartphone size={18} aria-hidden /> {item.name}</button>
              {' '}<span className="chip">{t(item.online ? 'Online' : states[item.status] ?? item.status)}</span>
              <p className="muted">{[t(item.kind === 'browser' ? 'Browser' : 'Panel 480×480'), item.firmware, item.last_seen && when(item.last_seen), names(item.apps)].filter(Boolean).join(' · ')}</p>
              {open === item.id && <div>
                <PairForm busy={action.busy} submit={code => send(`/admin/terminals/${item.id}/pair`, 'POST', { code })} />
                <div className="actions">
                  <Button onClick={() => setTarget({ terminal_id: item.id })}>{t('Assign an app')}</Button>
                  {remove({ terminal_id: item.id }, item.apps)}
                  <CameraButton account={account} terminal={item.id} added={list.reload} />
                  {item.cameras.map(camera => <Button key={camera} disabled={action.busy} onClick={() => { void send(`/admin/terminals/${item.id}/cameras/${camera}`, 'DELETE') }}>{t('Remove {name}', { name: camera })}</Button>)}
                  {item.status !== 'revoked' && <Button variant="danger" disabled={action.busy} onClick={() => confirm.ask(t('Revoke {name}? It signs out and has to be paired again. Its cameras stop working.', { name: item.name }), () => { void send(`/admin/terminals/${item.id}/revoke`, 'POST') })}>{t('Revoke')}</Button>}
                </div>
              </div>}
            </li>)}</ul>
          </Panel>
        })}
      </>
    }}</Loaded>
    <ScreenFaceSetting account={account} />
    {confirm.dialog}
    {adding && <AddDialog close={() => setAdding(false)} save={async body => { if (await send('/admin/terminals', 'POST', body)) setAdding(false) }} />}
    {target && <AssignDialog apps={approved.data?.items ?? []} account={account}
      campus={'campus' in target ? target.campus : list.data?.items.find(item => item.id === target.terminal_id)?.campus ?? ''} close={() => setTarget(undefined)} notice={action.notice}
      save={async body => { if (await send('/admin/device-assignments', 'PUT', { ...(body as object), ...target })) setTarget(undefined) }} />}
  </div>
}

function PairForm({ busy, submit }: { busy: boolean; submit: (code: string) => Promise<boolean> }) {
  const t = useT()
  const [code, setCode] = useState('')
  return <form onSubmit={event => { event.preventDefault(); void submit(code).then(done => { if (done) setCode('') }) }}>
    <label>{t('Code shown on the screen')}<input value={code} maxLength={16} autoComplete="off" onChange={event => setCode(event.target.value)} /></label>
    <Button type="submit" disabled={busy || code.replace(/[- ]/g, '').length < 8}>{t('Pair')}</Button>
  </form>
}

function CameraButton({ account, terminal, added }: { account: string; terminal: string; added: () => void }) {
  const t = useT()
  const action = useAction()
  const [token, setToken] = useState('')
  return <>
    <Button disabled={action.busy} onClick={() => { void action.run(async () => {
      setToken((await api<{ token: string }>(`/admin/terminals/${terminal}/cameras`, 'POST', undefined, account)).token)
      added()
    }) }}>{t('Add a camera')}</Button>
    {token && <Dialog title={t('Camera token')} close={() => setToken('')}><p>{t('Copy it into the camera now. It is not shown again.')}</p><pre>{token}</pre></Dialog>}
  </>
}

function AddDialog({ close, save }: { close: () => void; save: (body: unknown) => Promise<void> }) {
  const t = useT()
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    void save(Object.fromEntries(new FormData(event.currentTarget)))
  }
  return <Dialog title={t('Add a screen')} close={close}><form onSubmit={submit}>
    <label>{t('Name')}<input name="name" required maxLength={64} /></label>
    <label>{t('Campus')}<input name="campus" required maxLength={64} /></label>
    <label>{t('Location')}<input name="location" maxLength={128} /></label>
    <label>{t('Kind')}<select name="kind"><option value="panel-480">{t('Panel 480×480')}</option><option value="browser">{t('Browser')}</option></select></label>
    <Button type="submit" variant="primary">{t('Add')}</Button>
  </form></Dialog>
}

function AssignDialog({ apps, account, campus, close, save, notice }: { apps: Approved['items']; account: string; campus: string; close: () => void; save: (body: unknown) => Promise<void>; notice: React.ReactNode }) {
  const t = useT()
  const [app, setApp] = useState('')
  const [number, setNumber] = useState(0)
  const [config, setConfig] = useState('{}')
  const chosen = apps.find(item => item.id === app) ?? apps[0]
  const release = chosen?.releases.find(item => item.number === number) ?? chosen?.releases[0]
  let parsed: unknown
  try { parsed = JSON.parse(config) } catch { parsed = undefined }
  return <Dialog title={t('Assign an app')} close={close}>
    {!chosen || !release ? <p>{t('No approved screen releases yet.')}</p> : <form className="screen-config" onSubmit={event => { event.preventDefault(); void save({ app_id: chosen.id, release: release.number, config: parsed }) }}>
      <label>{t('App name')}<select value={chosen.id} onChange={event => { setApp(event.target.value); setNumber(0); setConfig('{}') }}>{apps.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label>{t('Release')}<select value={release.number} onChange={event => setNumber(Number(event.target.value))}>{chosen.releases.map(item => <option key={item.number} value={item.number}>#{item.number}</option>)}</select></label>
      {parsed !== null && typeof parsed === 'object' && <ConfigFields key={`${chosen.id}/${release.number}`} account={account}
        path={`/admin/device-apps/${chosen.id}/${release.number}/options?campus=${encodeURIComponent(campus)}`}
        schema={release.config as Schema} value={parsed as Record<string, unknown>} change={value => setConfig(JSON.stringify(value))} />}
      <details><summary>{t('Advanced')}</summary>
        <label>{t('Configuration (JSON)')}<textarea rows={6} value={config} onChange={event => setConfig(event.target.value)} spellCheck={false} /></label>
        <p className="muted">{t('Configuration schema')}</p><pre>{JSON.stringify(release.config, null, 2)}</pre>
      </details>
      {notice}
      <Button type="submit" variant="primary" disabled={parsed === undefined}>{t('Save')}</Button>
    </form>}
  </Dialog>
}

/** One control per property of the app's schema; anything else stays in the JSON under Advanced. */
function ConfigFields({ schema, value, change, path, account }: { schema: Schema; value: Record<string, unknown>; change: (value: Record<string, unknown>) => void; path: string; account: string }) {
  const t = useT()
  const options = useResource<{ options: Options }>(path, account).data?.options ?? {}
  const set = (name: string, next: unknown) => {
    const copy = { ...value }
    if (next === undefined || next === '' || (Array.isArray(next) && !next.length)) delete copy[name]
    else copy[name] = next
    change(copy)
  }
  const numeric = (field?: Schema) => field?.type === 'integer' || field?.type === 'number'
  return <>{Object.entries(schema.properties ?? {}).map(([name, field]) => {
    const label = field.title ?? name
    const required = schema.required?.includes(name)
    const current = value[name]
    const choices = options[name] ?? (field.enum ?? field.items?.enum)?.map(item => ({ value: item, title: String(item) }))
    if (field.type === 'boolean') return <label key={name} className="screen-check"><input type="checkbox" checked={current === true} onChange={event => set(name, event.target.checked)} /> {label}</label>
    if (field.type === 'array' && choices) {
      const picked = Array.isArray(current) ? current as (string | number)[] : []
      return <fieldset key={name}><legend>{label}</legend>{choices.map(choice => <label key={choice.value} className="screen-check">
        <input type="checkbox" checked={picked.includes(choice.value)} onChange={event => set(name, event.target.checked ? [...picked, choice.value] : picked.filter(item => item !== choice.value))} /> {choice.title}
      </label>)}</fieldset>
    }
    if (field.type === 'array' && (field.items?.type === 'string' || numeric(field.items))) {
      const text = Array.isArray(current) ? current.join('\n') : ''
      return <label key={name}>{label}<span className="muted"> · {t('One per line')}</span><textarea rows={3} required={required} defaultValue={text}
        onChange={event => set(name, event.target.value.split('\n').map(line => line.trim()).filter(Boolean).map(line => numeric(field.items) && Number.isFinite(Number(line)) ? Number(line) : line))} /></label>
    }
    if (choices) return <label key={name}>{label}<select required={required} value={String(current ?? '')} onChange={event => set(name, choices.find(choice => String(choice.value) === event.target.value)?.value)}>
      <option value="">{t('Not set')}</option>{choices.map(choice => <option key={choice.value} value={choice.value}>{choice.title}</option>)}
    </select></label>
    if (field.type === 'string' || numeric(field)) return <label key={name}>{label}<input type={numeric(field) ? 'number' : 'text'} step={field.type === 'integer' ? 1 : 'any'} required={required}
      value={String(current ?? '')} onChange={event => set(name, numeric(field) && event.target.value !== '' ? Number(event.target.value) : event.target.value)} /></label>
    return null
  })}</>
}
