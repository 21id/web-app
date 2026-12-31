import { useState } from 'react'
import { api, RequestError } from '../api'
import { errorText } from '../api-platform'
import { ReviewState } from '../components/review-state'
import { Button, ErrorMessage, Panel } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { CopyButton, LoadState } from '../pages/developer-ui'
import { useAction, useResource } from '../pages/admin/shared'
import type { ManagedWidget } from './api'
import { WidgetPreview } from './preview'

const example = `"widgets": [{
  "key": "peers",
  "title": {"en": "Peers online"},
  "description": {"en": "Who is on campus now"},
  "entry": "widgets/peers.html",
  "sizes": ["small", "wide"],
  "refresh_seconds": 300,
  "scopes": [],
  "data": "/api/widgets/peers",
  "demo": {"online": 12}
}]`
const statusNames = { draft: 'Not sent for review', pending: 'Pending review', approved: 'Approved', rejected: 'Rejected' }

export function WidgetStatus({ widget }: { widget: ManagedWidget }) {
  const t = useT()
  return <>
    <span className={`chip ${widget.status === 'approved' ? 'verified' : widget.status === 'rejected' ? 'danger-chip' : widget.status === 'pending' ? 'sensitive' : ''}`}>{t(statusNames[widget.status])}</span>
    {widget.live && widget.status !== 'approved' && <span className="chip verified">{t('Live')}</span>}
    {widget.hidden && <span className="chip danger-chip">{t('Hidden')}</span>}
    {widget.retired && <span className="chip">{t('Not in the latest version')}</span>}
  </>
}

/** The widgets of one app for its owner: private preview, review state, submit. */
export function WidgetOwner({ id, account }: { id: string; account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const base = `/apps/${encodeURIComponent(id)}/widgets`
  const resource = useResource<{ items: ManagedWidget[] }>(`${base}?lang=${locale}`, account)
  const state = useAction(resource.reload)
  const [refused, setRefused] = useState<ManagedWidget>()

  async function submit(widget: ManagedWidget) {
    setRefused(undefined)
    const done = await state.run(async () => {
      try {
        await api(`${base}/${encodeURIComponent(widget.key)}/submit`, 'POST', { revision: widget.revision }, account)
      } catch (error) {
        if (error instanceof RequestError && error.code === 'widget_scope_not_approved') { setRefused(widget); return }
        throw error
      }
    })
    if (done) resource.reload()
  }

  return <Panel title={t('Widgets')}>
    <p className="muted">{t('Parts of your app that students put on their home screen. They change for students only after a review.')}</p>
    {state.notice}
    {!resource.data ? <LoadState error={resource.error === undefined ? '' : errorText(resource.error)} loading={t('Loading…')} retry={resource.reload} />
      : resource.data.items.length ? <ul className="widget-managed">{resource.data.items.map(widget => <li key={widget.id}>
        <WidgetPreview widget={widget} demo={widget.demo} reload={resource.reload} />
        <div>
          <div className="action-head"><h3>{widget.title}</h3><WidgetStatus widget={widget} /></div>
          <p className="muted">{widget.description}</p>
          <small>{t('Private preview with demo data. Version {version}.', { version: widget.deployment })}</small>
          {widget.status === 'rejected' && <p className="notice">{t('Rejected: {reason}', { reason: widget.review_reason || t('No reason given.') })}</p>}
          <ReviewState status={widget.status} submitted={widget.submitted_at} reviewed={widget.reviewed_at} />
          {widget.hidden && <p className="notice">{t('Hidden by an administrator: {reason}', { reason: widget.hidden_reason || t('No reason given.') })}</p>}
          {widget.live && widget.status !== 'approved' && <p>{t('Students still see the approved version.')}</p>}
          {refused?.id === widget.id && <ErrorMessage>{t('The mini-app does not have all permissions of this widget. Add them in its settings first: {scopes}', { scopes: widget.scopes.join(', ') })}</ErrorMessage>}
          {(widget.status === 'draft' || widget.status === 'rejected') && !widget.retired && <Button variant="primary" disabled={state.busy} onClick={() => { void submit(widget) }}>{t('Submit for review')}</Button>}
        </div>
      </li>)}</ul>
        : <>
          <p>{t('No widgets in the deployed version. Add this to 21id.json, create the page and deploy again:')}</p>
          <pre tabIndex={0}>{example}</pre>
          <CopyButton value={example} />
        </>}
  </Panel>
}
