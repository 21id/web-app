import { useCallback, useEffect, useState } from 'react'
import { CreditCard, RefreshCw } from 'lucide-react'
import { api } from '../api'
import { Button, Checkbox, ErrorMessage, Heading, Panel } from '../components/ui'
import './issuance.css'

type Details = { name: string; surname: string; nickname: string; campus: string; photo_url: string }
type PhysicalCard = { id: string; status: string; document?: string; technology: string; details: Details }
type Registry = { rows: PhysicalCard[]; preview: Details; version: string }
type Series = { id: string; name: string; limit: number; reserved: number; paid: number; price_tiyin: number; pickup_campuses: string[]; details_deadline: string; offer_url: string; offer_version: string; audience: 'all_verified' | 'submitted' }
type Order = { id: string; application_id: string; series_id: string; status: string; payment_status: string; price_tiyin: number; pickup_campus: string; offer_version: string; checkout_url: string | null; payment_view_url: string | null }

function secureLink(value: string | null, receipt = false) {
  if (!value) return undefined
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && (!receipt || url.hostname === 'checkout.multicard.uz') ? url.href : undefined
  } catch { return undefined }
}
const money = (value: number) => `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(value / 100)} UZS`

function Portrait({ details }: { details: Details }) {
  return <div className="issuance-portrait">{details.photo_url && <img src={details.photo_url} alt="Photograph for printing" />}<div><strong>{details.name} {details.surname}</strong><p>{details.nickname} · {details.campus}</p></div></div>
}

export function PhysicalIssuance({ account }: { account: string }) {
  const [registry, setRegistry] = useState<Registry>()
  const [series, setSeries] = useState<Series[]>([])
  const [orders, setOrders] = useState<Order[]>([])
  const [selected, setSelected] = useState(() => {
    const values = new URLSearchParams(window.location.search).getAll('series')
    return values.length === 1 && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(values[0]) ? values[0].toLowerCase() : ''
  })
  const [campus, setCampus] = useState('')
  const [printConsent, setPrintConsent] = useState(false)
  const [offerConsent, setOfferConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [loaded, setLoaded] = useState(false)
  const load = useCallback(async (refresh = false) => {
    const [cards, available, existing] = await Promise.all([
      api<Registry>('/physical', 'GET', undefined, account),
      api<Series[]>('/issuance/series', 'GET', undefined, account),
      api<Order[]>('/issuance/orders', 'GET', undefined, account),
    ])
    const current = refresh ? await Promise.all(existing.map(order => order.status === 'reserved' ? api<Order>(`/issuance/orders/${encodeURIComponent(order.id)}/refresh`, 'POST', {}, account) : Promise.resolve(order))) : existing
    setRegistry(cards); setSeries(available); setOrders(current); setLoaded(true)
    setSelected(value => available.some(item => item.id === value && new Date(item.details_deadline).getTime() > Date.now() && item.reserved + item.paid < item.limit) ? value : '')
  }, [account])
  useEffect(() => {
    let active = true
    const update = () => { if (document.visibilityState === 'visible') void load(true).catch(e => { if (active) setError((e as Error).message) }) }
    void load(true).catch(e => { if (active) setError((e as Error).message) })
    window.addEventListener('focus', update)
    document.addEventListener('visibilitychange', update)
    return () => { active = false; window.removeEventListener('focus', update); document.removeEventListener('visibilitychange', update) }
  }, [load])
  useEffect(() => { setPrintConsent(false) }, [registry?.version])
  const chosen = series.find(item => item.id === selected)
  useEffect(() => { setCampus(''); setOfferConsent(false) }, [chosen?.id, chosen?.offer_version])
  const application = registry?.rows.find(card => ['submitted', 'approved'].includes(card.status))
  const existingCard = registry?.rows.some(card => !['revoked', 'rejected'].includes(card.status))
  const order = application && orders.find(item => item.application_id === application.id && item.status !== 'cancelled')
  const open = chosen && new Date(chosen.details_deadline).getTime() > Date.now() && chosen.reserved + chosen.paid < chosen.limit
  const detailsReady = registry?.preview.name && registry.preview.surname && registry.preview.photo_url
  async function run(action: () => Promise<unknown>) {
    setBusy(true); setError('')
    try { await action(); await load(); setPrintConsent(false) } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  return <div className="issuance-page">
    <Heading title="Physical card" subtitle="21ID Classic · Review your print details and reserve a physical card." action={<Button icon={RefreshCw} disabled={busy} onClick={() => void run(() => load(true))}>Refresh</Button>} />
    <ErrorMessage>{error}</ErrorMessage>
    {!loaded && !error && <p role="status">Loading physical cards…</p>}
    {registry && <>
      {(!existingCard || application) && <Panel title="Your print details">
        <Portrait details={registry.preview} />
        <p className="muted">Update your photograph and full name in <a href="/">Profile</a>, then approve the latest details here.</p>
        {detailsReady ? <div className="form"><Checkbox checked={printConsent} onChange={event => setPrintConsent(event.target.checked)}>I approve this photograph and these personal details for printing.</Checkbox><Button variant="primary" disabled={busy || !printConsent || (!!application && orders.some(item => item.application_id === application.id && (['printed', 'delivered'].includes(item.status) || series.some(s => s.id === item.series_id && new Date(s.details_deadline).getTime() <= Date.now()))))} onClick={() => void run(() => api(application ? `/physical/${encodeURIComponent(application.id)}` : '/physical', application ? 'PATCH' : 'POST', { approve: true, version: registry.version, card_type: '21ID Original' }, account))}>{application ? 'Approve updated print details' : 'Submit physical card application'}</Button></div> : <p>Save a photograph and full name in your profile before applying. A verified linked account is required.</p>}
      </Panel>}
      {!order && <Panel title="Choose an issuance series"><div className="form">
        <label>Open series<select value={selected} onChange={event => { setSelected(event.target.value); setCampus(''); setOfferConsent(false) }}><option value="">Select a series</option>{series.map(item => <option key={item.id} value={item.id} disabled={new Date(item.details_deadline).getTime() <= Date.now() || item.reserved + item.paid >= item.limit}>{item.name} · {money(item.price_tiyin)}{new Date(item.details_deadline).getTime() <= Date.now() ? ' · Closed' : item.reserved + item.paid >= item.limit ? ' · Sold out' : ''}</option>)}</select></label>
        {!series.length && <p>No issuance series are open yet. Your existing cards remain available below.</p>}
        {chosen && <><div className="issuance-terms"><strong>{money(chosen.price_tiyin)}</strong><p>Photo and name changes close: <strong>{new Date(chosen.details_deadline).toLocaleString()}</strong></p><p>Pickup is available only at the campuses listed below. {chosen.audience === 'submitted' ? 'A submitted physical card application is required.' : 'A verified linked account is required.'}</p></div><label>Pickup campus<select value={campus} onChange={event => setCampus(event.target.value)}><option value="">Select an eligible pickup campus</option>{chosen.pickup_campuses.map(value => <option key={value} value={value}>{value}</option>)}</select></label><Checkbox checked={offerConsent} onChange={event => setOfferConsent(event.target.checked)}>I accept the {secureLink(chosen.offer_url) ? <a href={secureLink(chosen.offer_url)} target="_blank" rel="noopener noreferrer">offer, version {chosen.offer_version}</a> : `offer, version ${chosen.offer_version}`}.</Checkbox><p className="muted">Payment is processed by Multicard using Uzum. Returning from checkout does not confirm payment; we check the server for confirmation.</p><Button variant="primary" disabled={busy || !application || !open || !campus || !offerConsent} onClick={() => void run(async () => { const created = await api<Order>('/issuance/checkout', 'POST', { series_id: chosen.id, application_id: application!.id, pickup_campus: campus, offer_version: chosen.offer_version, agree: true, method: 'uzum' }, account); setOrders(current => [...current.filter(item => item.id !== created.id), created]) })}>Reserve and create checkout</Button>{!application && <p>Submit your print details before checkout.</p>}</>}
      </div></Panel>}
      {orders.map(item => { const checkout = secureLink(item.checkout_url); const receipt = secureLink(item.payment_view_url, true); const terms = series.find(s => s.id === item.series_id); return <Panel key={item.id} title={terms?.name || 'Physical card order'}><div className="issuance-order"><p><strong>{money(item.price_tiyin)}</strong> · {item.pickup_campus}</p><p role="status">Order: {item.status} · Payment: {item.payment_status}</p><p>Accepted offer version: {item.offer_version}</p>{terms && <p>Photo and name cutoff: {new Date(terms.details_deadline).toLocaleString()}</p>}<div className="issuance-actions">{item.status === 'reserved' && item.payment_status === 'pending' && checkout && <a className="button primary" href={checkout} target="_blank" rel="noopener noreferrer">Continue to payment</a>}{receipt && <a className="button secondary" href={receipt} target="_blank" rel="noopener noreferrer">View Multicard receipt</a>}<Button disabled={busy} onClick={() => void run(() => api(`/issuance/orders/${encodeURIComponent(item.id)}/refresh`, 'POST', {}, account))}>Check payment status</Button></div>{['unknown', 'creating'].includes(item.payment_status) && <p>Payment creation has not been confirmed. Do not create another payment; refresh the status or contact support.</p>}</div></Panel> })}
      {registry.rows.map(card => <Panel key={card.id} title={card.document ? `21ID Classic · ${card.document}` : 'Physical card application'}><div className="issuance-card-status"><CreditCard aria-hidden /><strong>{card.status}</strong></div><Portrait details={card.details} /><p className="muted">{card.technology}</p></Panel>)}
    </>}
  </div>
}
