import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Button, ErrorMessage, Panel } from '../components/ui'
import { api, RequestError } from '../api'
import { useT } from '../i18n'
import { paymentLabel, statusLabel } from './issuance'

type Series = { id: string; name: string; limit: number; price_tiyin: number; pickup_campuses: string[]; details_deadline: string; offer_url: string; offer_version: string; audience: 'all_verified' | 'submitted'; reserved: number; paid: number; announced_at: string | null }
type Order = { id: string; application_id: string; status: string; payment_status: string; pickup_campus: string; ready_to_print: boolean; uid?: string | null; checkout_url?: string | null; receipt_url?: string | null }
type Row = { id: string; application_id: string | null; name: string; surname: string; nickname: string; campus: string; document: string | null; status: string; payment_status: string; legacy: boolean }
type Registry = { rows: Row[]; total: number; offset: number; limit: number }
type Kind = 'applications' | 'digital' | 'physical'
const base = '/admin/issuance'

export function IssuanceAdmin({ account }: { account: string }) {
  const t = useT()
  const [series, setSeries] = useState<Series[]>([])
  const [selected, setSelected] = useState('')
  const [orders, setOrders] = useState<Order[]>([])
  const [kind, setKind] = useState<Kind>('applications')
  const [offset, setOffset] = useState(0)
  const [registry, setRegistry] = useState<Registry>()
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [preview, setPreview] = useState<Series>()
  const [revealed, setRevealed] = useState<{ id: string; key: string }>()
  const [backupCursor, setBackupCursor] = useState<string | null>(null)
  const [backupPage, setBackupPage] = useState(1)
  const [backupComplete, setBackupComplete] = useState(false)
  useEffect(() => { let active = true; void api<Series[]>(base + '/series', 'GET', undefined, account).then(v => { if (active) setSeries(v) }).catch(e => { if (active) setError(e.message) }); return () => { active = false } }, [account, revision])
  useEffect(() => { let active = true; setRegistry(undefined); void api<Registry>(`/admin/card-registry?kind=${kind}&offset=${offset}&limit=50`, 'GET', undefined, account).then(v => { if (active) setRegistry(v) }).catch(e => { if (active) setError(e.message) }); return () => { active = false } }, [account, kind, offset, revision])
  useEffect(() => { let active = true; setOrders([]); if (selected) void api<Order[]>(base + '/orders?series_id=' + encodeURIComponent(selected), 'GET', undefined, account).then(v => { if (active) setOrders(v) }).catch(e => { if (active) setError(e.message) }); return () => { active = false } }, [account, selected, revision])
  useEffect(() => { if (!revealed) return; const timer = window.setTimeout(() => setRevealed(undefined), 20000); const hide = () => { if (document.hidden) setRevealed(undefined) }; document.addEventListener('visibilitychange', hide); return () => { clearTimeout(timer); document.removeEventListener('visibilitychange', hide) } }, [revealed])
  useEffect(() => { setRevealed(undefined) }, [account, selected, kind])
  async function run<T>(path: string, body: unknown, done?: (result: T) => void) {
    if (busy) return
    setBusy(true); setError(''); setMessage('')
    try { const result = await api<T>(path, 'POST', body, account); done?.(result); setRevision(v => v + 1); setMessage(t('Saved')) } catch (e) { setError(e instanceof RequestError && e.status === 409 ? t('Conflict: {message}. No automatic retry was attempted; review the current order and merchant evidence before another action.', { message: e.message }) : (e as Error).message) } finally { setBusy(false) }
  }
  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    const deadline = new Date(String(form.get('details_deadline'))).toISOString()
    void run<Series>(base + '/series', { name: form.get('name'), limit: Number(form.get('limit')), price_tiyin: Math.round(Number(form.get('price')) * 100), pickup_campuses: String(form.get('campuses')).split(',').map(v => v.trim()).filter(Boolean), details_deadline: deadline, audience: form.get('audience'), offer_url: form.get('offer_url'), offer_version: form.get('offer_version') }, row => setSelected(row.id))
  }
  function backup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = new FormData(event.currentTarget)
    void run<Record<string, unknown>>(base + '/keys/backup', { public_key_pem: form.get('public_key_pem'), cursor: backupCursor, limit: 100 }, result => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(result)], { type: 'application/json' }))
      const link = document.createElement('a'); link.href = url; link.download = `21id-encrypted-key-backup-page-${backupPage}.json`; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 1000)
      setBackupCursor(typeof result.cursor === 'string' ? result.cursor : null)
      setBackupComplete(typeof result.cursor !== 'string')
      setBackupPage(page => page + 1)
    })
  }
  return <>
    <ErrorMessage>{error}</ErrorMessage>{message && <p role="status">{message}</p>}
    <Panel title={t('Card registry')}>
      <div className="manage-tabs" aria-label={t('Card registry views')}>{(['applications', 'digital', 'physical'] as const).map(value => <Button key={value} disabled={busy} variant={kind === value ? 'primary' : 'secondary'} onClick={() => { setKind(value); setOffset(0) }}>{value === 'applications' ? t('Pending applications') : value === 'digital' ? t('Digital cards') : t('Physical cards')}</Button>)}</div>
      {!registry ? <p role="status">{t('Loading registry…')}</p> : <>
        <p className="muted">{t('{count} records', { count: registry.total })}</p>
        {registry.rows.map(row => <div className="manage-block" key={row.id}><strong>{[row.name, row.surname].filter(Boolean).join(' ') || row.nickname}</strong><p>{row.nickname} · {row.campus} · {row.document || t('Number pending')}</p><span className="chip">{statusLabel(t, row.status)}</span> <span className="chip">{row.legacy ? t('No online payment recorded') : paymentLabel(t, row.payment_status)}</span></div>)}
        {!registry.rows.length && <p>{t('No records in this view.')}</p>}
        <div className="manage-actions"><Button disabled={!offset} onClick={() => setOffset(v => Math.max(0, v - 50))}>{t('Previous')}</Button><Button disabled={offset + 50 >= registry.total} onClick={() => setOffset(v => v + 50)}>{t('Next')}</Button></div>
      </>}
    </Panel>
    <Panel title={t('Create a physical-card series')}>
      <p className="muted">{t('Students must approve their photograph and printed name before the deadline. Creating a series does not send an announcement.')}</p>
      <form className="form" onSubmit={create}>
        <label>{t('Series name')}<input name="name" required maxLength={120} /></label>
        <label>{t('Card limit')}<input name="limit" type="number" min={1} step={1} required /></label>
        <label>{t('Price · UZS')}<input name="price" type="number" min="0.01" step="0.01" required /></label>
        <label>{t('Pickup campuses · comma separated')}<input name="campuses" required /></label>
        <label>{t('Photo and name approval deadline')}<input name="details_deadline" type="datetime-local" required /></label>
        <label>{t('Audience')}<select name="audience"><option value="all_verified">{t('All verified students')}</option><option value="submitted">{t('Students with submitted applications')}</option></select></label>
        <label>{t('Immutable offer version')}<input name="offer_version" required pattern="[a-zA-Z0-9._-]{1,80}" /></label>
        <label>{t('HTTPS offer URL · path must contain version')}<input name="offer_url" type="url" required pattern="https://.*" /></label>
        <Button type="submit" variant="primary" disabled={busy}>{t('Create series')}</Button>
      </form>
    </Panel>
    <Panel title={t('Series and fulfillment')}>
      <label>{t('Series')}<select value={selected} onChange={event => { setSelected(event.target.value); setPreview(undefined); setRevealed(undefined) }}><option value="">{t('Choose a series')}</option>{series.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}</select></label>
      {series.filter(row => row.id === selected).map(row => <div className="manage-block" key={row.id}>
        <p>{t('{paid} paid · {reserved} reserved · {limit} limit', { paid: row.paid, reserved: row.reserved, limit: row.limit })} · {(row.price_tiyin / 100).toLocaleString()} UZS</p>
        <p>{t('Pickup')}: {row.pickup_campuses.join(', ')} · {t('Details due {date}', { date: new Date(row.details_deadline).toLocaleString() })}</p>
        <a href={row.offer_url} target="_blank" rel="noreferrer">{t('Offer')} · {row.offer_version}</a>
        <div className="manage-actions"><Button disabled={busy} onClick={() => { void navigator.clipboard.writeText(row.offer_url).then(() => setMessage(t('Offer URL copied'))).catch(() => setError(t('Could not copy the offer URL'))) }}>{t('Copy offer URL')}</Button><Button disabled={busy || !!row.announced_at} onClick={() => setPreview(row)}>{row.announced_at ? t('Announced') : t('Preview announcement')}</Button></div>
      </div>)}
      {preview && <section className="manage-block" aria-label="Announcement preview"><h3>{t('Review before broadcasting')}</h3><p>{t('Audience')}: {preview.audience === 'all_verified' ? t('All verified students') : t('Students with submitted applications')}</p><p>{preview.name} · {(preview.price_tiyin / 100).toLocaleString()} UZS · {t('{limit} cards', { limit: preview.limit })}. {t('Approve your photo and name by {date}.', { date: new Date(preview.details_deadline).toLocaleString() })} {t('Pickup')}: {preview.pickup_campuses.join(', ')}.</p><p>{t('Offer')}: {preview.offer_url}</p><img src="/issuance-preview.png" alt={t('Synthetic example card preview. All names, numbers and portrait are fake.')} style={{ maxWidth: '100%', width: 360 }} /><p className="muted">{t('Preview image uses fake data only. Confirming queues the announcement for this audience.')}</p><Button disabled={busy} variant="primary" onClick={() => { if (window.confirm(t('Broadcast this preview to the displayed audience?'))) void run(base + '/series/' + encodeURIComponent(preview.id) + '/announce', {}, () => setPreview(undefined)) }}>{t('Confirm broadcast')}</Button> <Button onClick={() => setPreview(undefined)}>{t('Cancel')}</Button></section>}
      {selected && !orders.length && <p>{t('No orders for this series.')}</p>}
      {orders.map(order => <div className="manage-block" key={order.id}><strong>{t('Order')} {order.id}</strong><p>{statusLabel(t, order.status)} · {paymentLabel(t, order.payment_status)} · {t('Pickup')}: {order.pickup_campus}</p>
        {order.receipt_url && <a href={order.receipt_url} target="_blank" rel="noreferrer">{t('Payment receipt')}</a>}
        {order.status === 'reserved' && ['creating', 'unknown'].includes(order.payment_status) && <form className="form" onSubmit={event => {
          event.preventDefault()
          const form = new FormData(event.currentTarget)
          if (!window.confirm(t('Attach this externally verified payment to order {id}? This is a privileged manual recovery decision.', { id: order.id }))) return
          void run(base + '/orders/' + encodeURIComponent(order.id) + '/reconcile', { payment_uuid: String(form.get('payment_uuid')).trim(), merchant_match_reference: String(form.get('merchant_match_reference')).trim(), merchant_match_confirmed: true })
        }}>
          <h3>{t('Administrator-only ambiguous payment recovery')}</h3>
          <p>{t('Raw payment state')}: <code>{order.payment_status}</code>. {t('The reservation remains held. Use external merchant evidence that uniquely matches this order; equal amounts alone are not evidence. The server may reject recovery with a conflict. Never retry automatically or create a replacement payment.')}</p>
          <label>{t('Provider payment UUID')}<input name="payment_uuid" required pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}" autoComplete="off" /></label>
          <label>{t('External merchant match evidence reference')}<textarea name="merchant_match_reference" required minLength={1} maxLength={500} /></label>
          <label><input name="merchant_match_confirmed" type="checkbox" required /> {t('I verified that external merchant evidence uniquely identifies this payment as belonging to this order.')}</label>
          <Button type="submit" disabled={busy}>{t('Confirm manual payment recovery')}</Button>
        </form>}
        {order.payment_status === 'paid' && <>
          {order.status === 'paid' && <Button disabled={busy} onClick={() => void run(base + '/orders/' + encodeURIComponent(order.id) + '/fulfillment', { status: 'bought' })}>{t('Mark bought')}</Button>}
          {order.status === 'bought' && <form className="form" onSubmit={event => { event.preventDefault(); const form = new FormData(event.currentTarget); void run(base + '/orders/' + encodeURIComponent(order.id) + '/prepare', { uid: form.get('uid') }) }}><label>{t('Hardware UID')}<input name="uid" required pattern="04[0-9a-fA-F]{12}" defaultValue={order.uid || ''} /></label><Button type="submit" disabled={busy}>{t('Prepare card')}</Button></form>}
          {order.status === 'bought' && order.ready_to_print && <Button disabled={busy} onClick={() => void run(base + '/orders/' + encodeURIComponent(order.id) + '/fulfillment', { status: 'printed' })}>{t('Mark printed')}</Button>}
          {order.status === 'printed' && <Button disabled={busy} onClick={() => void run(base + '/orders/' + encodeURIComponent(order.id) + '/fulfillment', { status: 'delivered' })}>{t('Mark delivered')}</Button>}
          {['paid', 'bought', 'printed', 'delivered'].includes(order.status) && <Button disabled={busy} onClick={() => { setRevealed(undefined); void run<{ key: string }>(base + '/keys/' + encodeURIComponent(order.application_id) + '/reveal', {}, result => setRevealed({ id: order.id, key: result.key })) }}>{t('Reveal key · 20 seconds')}</Button>}
          {revealed?.id === order.id && <div role="status"><code>{revealed.key}</code> <Button onClick={() => setRevealed(undefined)}>{t('Hide now')}</Button></div>}
        </>}
      </div>)}
    </Panel>
    <Panel title={t('Encrypted key backup')}><p>{t('Paste the operator’s RSA public key. Each download contains up to 100 encrypted records. Download every page until complete. Never paste a private key.')}</p><form className="form" onSubmit={backup}><label>{t('Operator public key · PEM')}<textarea name="public_key_pem" required minLength={64} maxLength={16384} onChange={() => { setBackupCursor(null); setBackupPage(1); setBackupComplete(false) }} /></label><Button type="submit" disabled={busy || backupComplete}>{backupCursor ? t('Download encrypted page {page}', { page: backupPage }) : t('Download encrypted backup · page 1')}</Button>{backupComplete && <p role="status">{t('All encrypted pages downloaded.')}</p>}{backupPage > 1 && <Button onClick={() => { setBackupCursor(null); setBackupPage(1); setBackupComplete(false) }}>{t('Start a new backup')}</Button>}</form></Panel>
  </>
}
