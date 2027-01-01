import { useState } from 'react'
import { Folder } from 'lucide-react'
import { api } from '../../api'
import { Button, Checkbox, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, Loaded, useAction, useResource } from './shared'
import './app-files.css'

type Limits = { total_bytes: number; file_bytes: number; download_bytes: number; files: number }
type FileUsage = { enabled: boolean; bytes: number; files: number; downloaded_bytes: number; month: string; limits: Limits }
type Totals = { bytes: number; files: number; downloaded_bytes: number; month: string; items: { app_id: string; name: string | null; enabled: boolean; bytes: number; files: number; downloaded_bytes: number; total_bytes: number }[] }

const MB = 1024 * 1024
const size = (bytes: number) => bytes < MB ? `${Math.ceil(bytes / 1024)} KB` : bytes < 1024 * MB ? `${(bytes / MB).toFixed(1)} MB` : `${(bytes / 1024 / MB).toFixed(2)} GB`

function Numbers({ data }: { data: FileUsage }) {
  const t = useT()
  const meter = (label: string, used: number, limit: number, text: string) => <div>
    <dt>{label}</dt><dd>{text}</dd>
    <dd><progress aria-label={label} max={limit || 1} value={Math.min(used, limit || 1)} /></dd>
  </div>
  return <dl className="facts file-meters">
    {meter(t('Storage'), data.bytes, data.limits.total_bytes, t('{spent} of {budget}', { spent: size(data.bytes), budget: size(data.limits.total_bytes) }))}
    {meter(t('Files'), data.files, data.limits.files, t('{spent} of {budget}', { spent: String(data.files), budget: String(data.limits.files) }))}
    {meter(t('Downloads this month'), data.downloaded_bytes, data.limits.download_bytes, t('{spent} of {budget}', { spent: size(data.downloaded_bytes), budget: size(data.limits.download_bytes) }))}
    <div><dt>{t('Largest file')}</dt><dd>{size(data.limits.file_bytes)}</dd></div>
  </dl>
}

/** The Files tab of one app: usage and limits. */
export function AppFiles({ id, account }: { id: string; account: string }) {
  const t = useT()
  const path = `/admin/apps/${encodeURIComponent(id)}/files`
  const resource = useResource<FileUsage & { hosted: boolean }>(path, account)
  const state = useAction()
  const [saved, setSaved] = useState(0)
  function save(form: FormData) {
    const megabytes = (name: string) => Math.round(Number(form.get(name)) * MB)
    const body = {
      enabled: form.has('enabled'),
      limits: { total_bytes: megabytes('total'), file_bytes: megabytes('file'), download_bytes: megabytes('download'), files: Number(form.get('files')) },
    }
    void state.run(() => api(path, 'PUT', body, account)).then(done => { if (done) { resource.reload(); setSaved(value => value + 1) } })
  }
  return <>
    {state.notice}
    <Loaded resource={resource}>{data => !data.hosted ? <Panel><Empty icon={Folder} title={t('Only apps hosted by 21ID can keep files.')} /></Panel> : <>
      <Panel title={t('Usage')}><Numbers data={data} /></Panel>
      <Panel title={t('Limits')}>
        <p className="muted">{t('Lower limits stop new uploads and links; stored files stay.')}</p>
        <Form key={saved} submit={save}>
          <div className="form">
            <Checkbox name="enabled" defaultChecked={data.enabled}>{t('This app may keep files')}</Checkbox>
            <label>{t('Total storage, MB')}<input name="total" type="number" min={0} max={102400} step="any" required defaultValue={data.limits.total_bytes / MB} /></label>
            <label>{t('One file, MB')}<input name="file" type="number" min={0} max={5120} step="any" required defaultValue={data.limits.file_bytes / MB} /></label>
            <label>{t('Downloads a month, MB')}<input name="download" type="number" min={0} max={1048576} step="any" required defaultValue={data.limits.download_bytes / MB} /></label>
            <label>{t('Number of files')}<input name="files" type="number" min={0} max={100000} step={1} required defaultValue={data.limits.files} /></label>
          </div>
          <div><Button type="submit" variant="primary" disabled={state.busy}>{t('Save')}</Button></div>
        </Form>
      </Panel>
    </>}</Loaded>
  </>
}

/** What the developer of a hosted app sees: numbers only. */
export function OwnFiles({ id, account }: { id: string; account: string }) {
  const t = useT()
  const resource = useResource<FileUsage>(`/apps/${encodeURIComponent(id)}/files`, account)
  return <Panel title={t('Files')}>
    <Loaded resource={resource}>{data => data.enabled ? <Numbers data={data} />
      : <p className="muted">{t('Files are off for this app. Ask a 21ID administrator to turn them on.')}</p>}</Loaded>
  </Panel>
}

/** Settings: files of all apps together. */
export function FilesTotal({ account }: { account: string }) {
  const t = useT()
  const resource = useResource<Totals>('/admin/files', account)
  return <Loaded resource={resource}>{data => <>
    <Panel title={t('Files of all apps')}>
      <dl className="facts">
        <div><dt>{t('Storage')}</dt><dd>{size(data.bytes)}</dd></div>
        <div><dt>{t('Files')}</dt><dd>{data.files}</dd></div>
        <div><dt>{t('Downloads this month')}</dt><dd>{size(data.downloaded_bytes)}</dd></div>
        <div><dt>{t('Month')}</dt><dd>{data.month}</dd></div>
      </dl>
    </Panel>
    <Panel title={t('By app')}>
      {data.items.length ? <ul className="file-apps">{data.items.map(item => <li key={item.app_id}>
        <a href={`/admin/apps/${encodeURIComponent(item.app_id)}?tab=files`}>{item.name ?? item.app_id}</a>
        <span>{t('{spent} of {budget}', { spent: size(item.bytes), budget: size(item.total_bytes) })} · {item.files} · ↓ {size(item.downloaded_bytes)}{item.enabled ? '' : ` · ${t('off')}`}</span>
      </li>)}</ul> : <Empty icon={Folder} title={t('No app keeps files yet.')} />}
    </Panel>
  </>}</Loaded>
}
