import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowRight, CreditCard, ImagePlus } from 'lucide-react'
import { api, RequestError } from '../api'
import type { Student } from '../api'
import { currentOrder, linkedSeries, price, refusedBlock, secureLink } from '../card-orders'
import type { Block, CardDraft, CardOrder, PublicSeries } from '../card-orders'
import { Button, Checkbox, Empty, ErrorMessage, Panel } from '../components/ui'
import { Skeleton } from '../components/skeleton'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import { settingsHref } from '../settings-routes'
import { OfferLink, SeriesFacts, SeriesUnavailable, useSeries } from './card-landing'
import { CardPhotoDialog } from './card-photo'
import { PrintPreview } from './card-preview'
import { OrderStatus } from './card-order-status'
import './card-order.css'

const reasonText = (reason: unknown) => reason instanceof Error ? reason.message : 'Request failed. Please try again.'
const cardType = '21ID Original'

/** When a new order is possible again, from the server's wait in seconds. */
function useLimitText() {
  const t = useT()
  const { locale } = useLocale()
  return (reason: unknown) => {
    const wait = reason instanceof RequestError && reason.code === 'order_limit' ? Number(reason.body?.retry_after ?? (reason.body?.detail as { retry_after?: number } | undefined)?.retry_after) : 0
    return wait > 0 ? t('You started 5 orders in the last 24 hours. You can order again after {date}.', { date: formatDate(Date.now() + wait * 1000, locale, { dateStyle: 'medium', timeStyle: 'short' }) }) : ''
  }
}

function OrderForm({ student, series, reloadSeries, placed, openOrder }: {
  student: Student; series: PublicSeries; reloadSeries: () => void
  placed: () => Promise<void>
  /** Shows an order that already exists. */
  openOrder: () => Promise<void>
}) {
  const t = useT()
  const { locale } = useLocale()
  const limitText = useLimitText()
  const [draft, setDraft] = useState<CardDraft>()
  const [campus, setCampus] = useState(series.pickup_campuses.length === 1 ? series.pickup_campuses[0] : '')
  const [printed, setPrinted] = useState(false)
  const [accepted, setAccepted] = useState(false)
  const [photo, setPhoto] = useState(false)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<{ block?: Block; text: string }>()
  const form = useRef<HTMLDivElement>(null)
  const load = useCallback(async () => setDraft(await api<CardDraft>('/issuance/card', 'GET', undefined, student.id)), [student.id])
  useEffect(() => { void load().catch((reason: unknown) => setProblem({ text: reasonText(reason) })) }, [load])
  useEffect(() => { if (problem?.block) form.current?.querySelector(`[data-block="${problem.block}"]`)?.scrollIntoView?.({ block: 'center' }) }, [problem])

  const refused = (block: Block) => problem?.block === block ? <ErrorMessage>{problem.text}</ErrorMessage> : null
  const show = (block: Block, text: string) => setProblem({ block, text })

  async function order() {
    if (!draft || busy) return
    if (draft.missing.includes('name')) return show('details', 'Add your name in the profile first.')
    if (draft.missing.includes('photo')) return show('photo', 'Add a photo for the card.')
    if (!campus) return show('pickup', 'Choose where you will pick the card up.')
    if (!printed) return show('details', 'Check the card and confirm that it can be printed like this.')
    if (!accepted) return show('offer', 'Read the public offer and accept it to order.')
    setBusy(true)
    setProblem(undefined)
    try {
      const created = await api<CardOrder>('/issuance/orders', 'POST', {
        series_id: series.id, pickup_campus: campus, offer_version: series.offer_version, details_version: draft.version, agree_offer: true, agree_print: true,
      }, student.id)
      const checkout = created.can_cancel ? secureLink(created.checkout_url) : undefined
      // The order page comes first, so Back from the payment page shows the order.
      await placed()
      if (checkout) location.assign(checkout)
    } catch (reason) {
      const code = reason instanceof RequestError ? reason.code : undefined
      if (code === 'order_exists' || code === 'card_exists') return openOrder().catch(() => undefined)
      const block = refusedBlock(code)
      setProblem({ block, text: limitText(reason) || reasonText(reason) })
      if (block === 'details') { setPrinted(false); await load().catch(() => undefined) }
      if (block === 'offer') { setAccepted(false); reloadSeries() }
      if (block === 'series') reloadSeries()
      // The provider did not answer: the order may exist, and must not be made twice.
      if (reason instanceof RequestError && reason.status === 503) await openOrder().catch(() => undefined)
    } finally {
      setBusy(false)
    }
  }

  if (!draft) return problem ? <ErrorMessage>{problem.text}</ErrorMessage> : <Skeleton shape="panels" count={2} label={t('Loading…')} />
  const hasPhoto = !draft.missing.includes('photo')
  return <div className="order-form" ref={form}>
    <Panel className="order-card" title={t('Your card')}>
      <PrintPreview student={student} details={draft} number={draft.student_id ?? student.card?.student_id} />
      <p className="muted">{t('The document number is assigned after payment.')}</p>
      <div data-block="photo">
        {refused('photo')}
        <Button icon={ImagePlus} variant={hasPhoto ? 'secondary' : 'primary'} disabled={busy} onClick={() => setPhoto(true)}>{hasPhoto ? t('Change photo') : t('Add photo')}</Button>
      </div>
      <div className="order-block" data-block="details">
        <p className="muted">{t('Name and surname come from your profile.')} <a href={settingsHref('profile')}>{t('Change them in the profile')}</a></p>
        {hasPhoto && !draft.missing.includes('name') && <Checkbox checked={printed} onChange={event => { setPrinted(event.target.checked); setProblem(undefined) }}>{t('Everything is right, print the card like this')}</Checkbox>}
        {refused('details')}
      </div>
    </Panel>
    <Panel className="order-pay" title={series.name}>
      <SeriesFacts series={series} />
      {series.pickup_campuses.length > 1 && <div className="form" data-block="pickup"><label>{t('Pickup campus')}<select value={campus} onChange={event => { setCampus(event.target.value); setProblem(undefined) }}>
        <option value="">{t('Choose a campus')}</option>{series.pickup_campuses.map(value => <option key={value}>{value}</option>)}</select></label>{refused('pickup')}</div>}
      <div className="order-block" data-block="offer">
        <OfferLink url={series.offer_url} version={series.offer_version} />
        <Checkbox checked={accepted} onChange={event => { setAccepted(event.target.checked); setProblem(undefined) }}>{t('I accept the public offer (version {version})', { version: series.offer_version })}</Checkbox>
        {refused('offer')}
      </div>
      <div data-block="series">{refused('series')}{problem && !problem.block && <ErrorMessage>{problem.text}</ErrorMessage>}</div>
      <Button className="order-submit" variant="primary" disabled={busy} onClick={() => { void order() }}>{busy ? t('Creating the order…') : t('Order and pay {price}', { price: price(series.price_tiyin, locale) })}</Button>
      <p className="muted order-note">{t('You pay on the page of the payment service. Your place is kept for 24 hours.')}</p>
    </Panel>
    {photo && <CardPhotoDialog account={student.id} rules={draft.photo_rules} close={() => setPhoto(false)}
      saved={next => { setDraft(next); setPrinted(false); setProblem(undefined); setPhoto(false) }} />}
  </div>
}

function SeriesChoice({ series }: { series: PublicSeries[] }) {
  const t = useT()
  const { locale } = useLocale()
  return <Panel title={t('Order a physical card')}>
    {!series.length ? <Empty icon={CreditCard} title={t('Ordering is not open now')}>{t('When cards can be ordered, the 21ID bot or your campus sends a link.')}</Empty>
      : <ul className="item-list">{series.map(item => <li className="list-row series-row" key={item.id}>
        <span className="tile-icon"><CreditCard size={19} aria-hidden /></span>
        <div className="row-copy"><strong><a href={`/physical?series=${item.id}`}>{item.name}</a></strong><span>{price(item.price_tiyin, locale)} · {t('Places left')}: {item.left}</span></div>
        <ArrowRight size={18} aria-hidden />
      </li>)}</ul>}
  </Panel>
}

interface Application { id: string; status: string; document?: string | null }

/** Asks for the latest payment status. An order that cannot be checked keeps its last known state. */
async function refreshOrders(orders: CardOrder[], account: string) {
  const results = await Promise.allSettled(orders.map(order => order.can_cancel ? api<CardOrder>(`/issuance/orders/${encodeURIComponent(order.id)}/refresh`, 'POST', {}, account) : order))
  const failed = results.find(result => result.status === 'rejected')
  return { orders: results.map((result, index) => result.status === 'fulfilled' ? result.value : orders[index]), problem: failed ? reasonText(failed.reason) : '' }
}

/** Ordering, the open order and the card that exists already: one page behind one link. */
export function PhysicalCard({ student }: { student: Student }) {
  const t = useT()
  const account = student.id
  const [search] = useState(() => window.location.search)
  const link = useSeries(search, account)
  const [data, setData] = useState<{ orders: CardOrder[]; cards: Application[]; series: PublicSeries[]; rules?: CardDraft['photo_rules'] }>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const load = useCallback(async (refresh = true) => {
    const [existing, registry, series] = await Promise.all([
      api<CardOrder[]>('/issuance/orders', 'GET', undefined, account),
      api<{ rows: Application[] }>('/physical', 'GET', undefined, account),
      api<PublicSeries[]>('/issuance/series', 'GET', undefined, account),
    ])
    const current = refresh ? await refreshOrders(existing, account) : { orders: existing, problem: '' }
    const rules = current.orders.some(order => order.can_change_details) ? (await api<CardDraft>('/issuance/card', 'GET', undefined, account)).photo_rules : undefined
    setData({ orders: current.orders, cards: registry.rows, series, rules })
    setError(current.problem)
  }, [account])
  useEffect(() => {
    let active = true
    const update = () => { if (document.visibilityState === 'visible') void load().catch((reason: unknown) => { if (active) setError(reasonText(reason)) }) }
    update()
    window.addEventListener('focus', update)
    document.addEventListener('visibilitychange', update)
    return () => { active = false; window.removeEventListener('focus', update); document.removeEventListener('visibilitychange', update) }
  }, [load])

  async function run(action: () => Promise<unknown>) {
    setBusy(true)
    setError('')
    try {
      await action()
      await load(false)
      // A cancelled order gives its place back: the count on the form is older.
      link.reload()
      return true
    } catch (reason) {
      // The payment arrived in the meantime: show the paid order, with the reason above it.
      if (reason instanceof RequestError && reason.code === 'order_already_paid') await load(false).catch(() => undefined)
      setError(reasonText(reason))
      return false
    } finally {
      setBusy(false)
    }
  }

  if (!data) return error ? <><ErrorMessage>{error}</ErrorMessage><Button onClick={() => { setError(''); void load().catch((reason: unknown) => setError(reasonText(reason))) }}>{t('Try again')}</Button> <a className="text-button" href="/">{t('Back to 21ID')}</a></>
    : <Skeleton shape="panels" count={2} label={t('Loading…')} />
  // A bot message names the order it is about; somebody else's order is not in the list and is ignored.
  const named = data.orders.find(order => order.id === new URLSearchParams(search).get('order'))
  const current = currentOrder(data.orders)
  const owned = data.cards.find(card => !['revoked', 'rejected', 'submitted', 'approved'].includes(card.status))
  const shown = [...new Set([...(named ? [named] : []), ...(current && (current.status !== 'delivered' || owned) ? [current] : []), ...data.orders.filter(order => order.needs_refund)])]
  const busyWithOrder = Boolean(current && current.status !== 'delivered')
  const canOrder = !busyWithOrder && !owned
  const past = data.orders.filter(order => !shown.includes(order))
  const wanted = linkedSeries(search).id
  // The list can be older than the answer about the linked series.
  const others = data.series.filter(item => item.id !== wanted)
  const view = (order: CardOrder) => <OrderStatus key={order.id} order={order} student={student} rules={data.rules} busy={busy} run={run}
    active={data.cards.some(card => card.id === order.application_id && card.status === 'active')}
    changePhoto={async draft => {
      await api(`/physical/${encodeURIComponent(order.application_id)}`, 'PATCH', { approve: true, version: draft.version, card_type: cardType }, account)
      await load(false)
    }} />
  return <div className="physical-card">
    <ErrorMessage>{error}</ErrorMessage>
    {busyWithOrder && wanted && current!.series_id !== wanted && !named && <p className="muted" role="status">{t('You already have an open order. Another card can be ordered only after it is finished.')}</p>}
    {shown.map(view)}
    {owned && !current && <Panel title={t('Physical card')}><Empty icon={CreditCard} title={t('You already have a physical card')}>{owned.document}</Empty></Panel>}
    {canOrder && (!link.linked ? <SeriesChoice series={data.series} />
      : link.error ? <><ErrorMessage>{link.error}</ErrorMessage><Button onClick={link.reload}>{t('Try again')}</Button></>
        : link.problem ? <><Panel><SeriesUnavailable problem={link.problem} series={link.series} /></Panel>{others.length > 0 && <SeriesChoice series={others} />}</>
          : !link.series ? <Skeleton shape="panels" count={2} label={t('Loading…')} />
            : <OrderForm key={link.series.id} student={student} series={link.series} reloadSeries={link.reload} placed={() => load(false)} openOrder={() => load(false)} />)}
    {past.length > 0 && <details className="past-orders"><summary>{t('Earlier orders')} ({past.length})</summary>{past.map(view)}</details>}
  </div>
}
