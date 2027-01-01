import { useState } from 'react'
import { api } from '../../api'
import { Button, Checkbox, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, Loaded, useAction, useResource } from './shared'

type Hosting = { hosted: boolean; db_mb: number | null; containers: number | null; reserved: boolean; global_admin: boolean; mail: boolean }

/** What an administrator gives one mini-app. An empty field keeps the platform's default. */
export function HostingLimits({ id, account }: { id: string; account: string }) {
  const t = useT()
  const path = `/admin/apps/${encodeURIComponent(id)}/hosting`
  const resource = useResource<Hosting>(path, account)
  const state = useAction()
  const [saved, setSaved] = useState(0)
  function save(form: FormData) {
    const body = {
      db_mb: Number(form.get('db_mb')) || null,
      containers: Number(form.get('containers')) || null,
      reserved: form.has('reserved'),
      global_admin: form.has('global_admin'),
      mail: form.has('mail'),
    }
    void state.run(() => api(path, 'PUT', body, account)).then(done => { if (done) { resource.reload(); setSaved(value => value + 1) } })
  }
  return <Panel title={t('Hosting')}>
    {state.notice}
    <Loaded resource={resource}>{data => <Form key={saved} submit={save}>
      <div className="form">
        {data.hosted && <>
          <label>{t('Database size, MB')}<input name="db_mb" type="number" min={1} max={1024} step={1} placeholder="50" defaultValue={data.db_mb ?? ''} /></label>
          <label>{t('Containers of this owner at once')}<input name="containers" type="number" min={1} max={5} step={1} placeholder="2" defaultValue={data.containers ?? ''} /></label>
          <Checkbox name="reserved" defaultChecked={data.reserved}>{t('Keep a place for this app')}</Checkbox>
        </>}
        <Checkbox name="global_admin" defaultChecked={data.global_admin}>{t('Tell this app who is a global administrator')}</Checkbox>
        {(data.hosted || data.mail) && <Checkbox name="mail" defaultChecked={data.mail}>{t('Let this app send invitations by e-mail from 21ID')}</Checkbox>}
      </div>
      <div><Button type="submit" variant="primary" disabled={state.busy}>{t('Save')}</Button></div>
    </Form>}</Loaded>
  </Panel>
}
