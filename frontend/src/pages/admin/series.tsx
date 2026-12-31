import { useEffect, useMemo, useState } from 'react'
import { ArrowLeft, Check, Copy, CreditCard, Download, Images, Megaphone, Plus } from 'lucide-react'
import { api, apiFile, RequestError } from '../../api'
import { inBatches, inGroup, nextStep, orderGroups, price } from '../../card-orders'
import type { AdminOrder, AdminSeries, Fulfilment, OrderGroup, SeriesState } from '../../card-orders'
import { Button, Dialog, Empty, ErrorMessage, Panel } from '../../components/ui'
import { formatDate } from '../../dates'
import { useLocale, useT } from '../../i18n'
import { CreateSeries } from './series-create'
import { SeriesOrder } from './series-order'
import { PhotoReview } from './series-photos'
import { Failure, Form, Loaded, useAction, useResource, useSearchState } from './shared'
import '../settings.css'
import './series.css'

const stateNames: Record<SeriesState, string> = { draft: 'Not opened', open: 'Open for orders', full: 'No places left', closed: 'Closed for orders' }
const groupNames: Record<OrderGroup, string> = {
  needs_refund: 'Refund needed', photo_review: 'Check photo', photo_rejected: 'New photo awaited', unpaid: 'Not paid', to_print: 'To print', printed: 'Ready for pickup', handed_over: 'Handed over', cancelled: 'Cancelled',
}
const urgent: OrderGroup[] = ['needs_refund', 'photo_review']
const stepNames: Record<Fulfilment, string> = { bought: 'Mark blank bought', printed: 'Mark printed', delivered: 'Mark handed over' }
const base = '/admin/issuance'
const exportRefusals: Record<string, string> = {
  student_number_missing: 'Nothing was downloaded: no personal number for {students}. Set up their campus and wave in Cards, Setup.',
  print_photo_missing: 'Nothing was downloaded: the stored photo is missing for {students}. Reject the photo of the order so the student can upload it again.',
}

function StateChip({ state }: { state: SeriesState }) {
  const t = useT()
  return <span className={`chip ${state === 'open' ? 'verified' : ''}`}>{t(stateNames[state])}</span>
}

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

/** Says how many people get the message before it is sent; the server refuses if the number has changed. */
function AnnounceDialog({ series, account, close, done }: { series: AdminSeries; account: string; close: () => void; done: (queued: number) => void }) {
  const t = useT()
  const audience = useResource<{ count: number }>(`${base}/series/${encodeURIComponent(series.id)}/audience`, account)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function send(expected: number) {
    setBusy(true)
    setError('')
    try {
      done((await api<{ queued: number }>(`${base}/series/${encodeURIComponent(series.id)}/announce`, 'POST', { expected }, account)).queued)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Request failed. Please try again.')
      if (reason instanceof RequestError && reason.code === 'audience_changed') audience.reload()
    } finally {
      setBusy(false)
    }
  }
  return <Dialog title={t('Announce in Telegram?')} close={close}>
    <ErrorMessage>{error}</ErrorMessage>
    <Loaded resource={audience}>{({ count }) => <>
      <p><strong>{t('People who get the message: {count}', { count })}</strong></p>
      <p className="muted">{series.audience === 'all_verified' ? t('All verified students') : t('Students with submitted applications')}. {t('The bot sends it once, with the link to this series. It cannot be taken back.')}{series.state === 'draft' && ` ${t('This also opens the series.')}`}</p>
      <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button>
        <Button variant="primary" icon={Megaphone} disabled={busy || !count} onClick={() => { void send(count) }}>{t('Send to {count}', { count })}</Button></div>
    </>}</Loaded>
  </Dialog>
}

function SeriesHead({ series, account, changed }: { series: AdminSeries; account: string; changed: () => void }) {
  const t = useT()
  const { locale } = useLocale()
  const state = useAction()
  const [asking, setAsking] = useState<'open' | 'close' | 'announce'>()
  const [message, setMessage] = useState('')
  const time = (value: string) => formatDate(value, locale, { dateStyle: 'medium', timeStyle: 'short' })
  const taken = series.limit - series.left
  const switchTo = (action: 'open' | 'close') => {
    setAsking(undefined)
    void state.run(async () => { await api(`${base}/series/${encodeURIComponent(series.id)}/${action}`, 'POST', undefined, account); changed() })
  }
  return <Panel title={series.name} action={<StateChip state={series.state} />}>
    <div className="series-head">
      <div><p>{t('{left} of {limit} left', { left: series.left, limit: series.limit })}</p><div className="series-meter" aria-hidden><i style={{ width: `${taken / series.limit * 100}%` }} /></div></div>
      <dl className="series-terms">
        <div><dt>{t('Price')}</dt><dd>{price(series.price_tiyin, locale)}</dd></div>
        <div><dt>{t('Orders and changes until')}</dt><dd>{time(series.details_deadline)}</dd></div>
        <div><dt>{t('Pickup')}</dt><dd>{series.pickup_campuses.join(', ')}</dd></div>
        <div><dt>{t('Offer')}</dt><dd><a href={series.offer_url} target="_blank" rel="noopener noreferrer">{series.offer_version}</a></dd></div>
      </dl>
      <div className="series-actions">
        {series.state === 'draft' ? <Button variant="primary" disabled={state.busy} onClick={() => setAsking('open')}>{t('Open without a message')}</Button>
          : <Button variant="primary" icon={Copy} onClick={() => { void navigator.clipboard.writeText(series.link).then(() => setMessage(t('Link copied.')), () => setMessage(series.link)) }}>{t('Copy link')}</Button>}
        {!series.announced_at && (series.state === 'draft' || series.state === 'open') && <Button icon={Megaphone} disabled={state.busy} onClick={() => setAsking('announce')}>{t('Announce in Telegram')}</Button>}
        {(series.state === 'open' || series.state === 'full') && <Button disabled={state.busy} onClick={() => setAsking('close')}>{t('Close ordering')}</Button>}
      </div>
      {series.announced_at && <p className="muted">{t('Announced {date}', { date: time(series.announced_at) })}</p>}
      {message && <p role="status">{message}</p>}
      {state.error !== undefined && state.notice}
    </div>
    {asking === 'open' && <Dialog title={t('Open the series?')} close={() => setAsking(undefined)}>
      <p className="muted">{t('Everyone with the link can order. Nobody gets a message.')}</p>
      <div className="dialog-actions"><Button onClick={() => setAsking(undefined)}>{t('Cancel')}</Button><Button variant="primary" onClick={() => switchTo('open')}>{t('Open')}</Button></div>
    </Dialog>}
    {asking === 'close' && <Dialog title={t('Close ordering?')} close={() => setAsking(undefined)}>
      <p className="muted">{t('Nobody can order any more, and the series cannot be opened again. Existing orders are paid, printed and handed over as usual. Nobody gets a message.')}</p>
      <div className="dialog-actions"><Button onClick={() => setAsking(undefined)}>{t('Cancel')}</Button><Button variant="danger" onClick={() => switchTo('close')}>{t('Close ordering')}</Button></div>
    </Dialog>}
    {asking === 'announce' && <AnnounceDialog series={series} account={account} close={() => setAsking(undefined)} done={queued => { setAsking(undefined); setMessage(t('Messages queued: {count}', { count: queued })); changed() }} />}
  </Panel>
}

interface BulkOutcome { step: Fulfilment; done: number; failed: { name: string; message: string }[] }

function Orders({ series, orders, account, changed }: { series: AdminSeries; orders: AdminOrder[]; account: string; changed: () => void }) {
  const t = useT()
  const { locale } = useLocale()
  const [group, setGroup] = useState<OrderGroup | ''>('')
  const [chosen, setChosen] = useState<string[]>([])
  const [reviewing, setReviewing] = useState(false)
  const [confirming, setConfirming] = useState<Fulfilment>()
  const [outcome, setOutcome] = useState<BulkOutcome>()
  const [exported, setExported] = useState('')
  const state = useAction()
  const passed = new Date(series.details_deadline).getTime() <= Date.now()
  const rows = orders.filter(order => !group || inGroup(order, group))
  const selectable = rows.filter(order => order.payment_status === 'paid' && order.status !== 'cancelled' && order.status !== 'delivered')
  const selected = orders.filter(order => chosen.includes(order.id) && selectable.includes(order))
  const ready = (step: Fulfilment) => selected.filter(order => nextStep(order, passed) === step)
  const steps = (Object.keys(stepNames) as Fulfilment[]).filter(step => ready(step).length)
  const pending = orders.filter(order => inGroup(order, 'photo_review'))

  async function advance(step: Fulfilment) {
    const wanted = ready(step)
    setConfirming(undefined)
    setOutcome(undefined)
    await state.run(async () => {
      const result: BulkOutcome = { step, done: 0, failed: [] }
      try {
        for (const batch of inBatches(wanted)) {
          const { results } = await api<{ results: { id: string; ok: boolean; message: string | null }[] }>(`${base}/orders/bulk`, 'POST', { order_ids: batch.map(order => order.id), status: step }, account)
          for (const row of results) {
            if (row.ok) result.done += 1
            else result.failed.push({ name: wanted.find(order => order.id === row.id)?.student.nickname ?? row.id, message: row.message ?? 'Request failed. Please try again.' })
          }
        }
      } finally {
        // Also after a lost connection: the earlier batches are saved.
        setOutcome(result)
        setChosen([])
        changed()
      }
    })
  }
  async function download() {
    setExported('')
    await state.run(async () => {
      let after = ''
      let page = 0
      try {
        do {
          const { blob, headers } = await apiFile(`${base}/series/${encodeURIComponent(series.id)}/print-export${after ? `?after=${encodeURIComponent(after)}` : ''}`, account)
          page += 1
          save(blob, `cards-${series.id.slice(0, 8)}-${page}.zip`)
          after = headers.get('X-Next-After') ?? ''
        } while (after)
      } catch (reason) {
        const refused = reason instanceof RequestError && Object.hasOwn(exportRefusals, reason.code ?? '') ? exportRefusals[reason.code!] : undefined
        const orders = refused && (reason as RequestError).body?.orders as { id: string; nickname: string }[] | undefined
        if (!refused || !orders) throw reason
        throw new Error(t(refused, { students: orders.map(order => `${order.nickname} (${order.id.slice(0, 8)})`).join(', ') }), { cause: reason })
      } finally {
        // Also when a later part is refused: the administrator sees the set is not complete.
        if (page) setExported(t('Files downloaded: {count}', { count: page }))
      }
    })
  }

  if (reviewing) return <PhotoReview orders={pending} account={account} decided={changed} close={() => setReviewing(false)} />
  return <Panel title={t('Orders')} action={<div className="series-actions">
    {pending.length > 0 && <Button variant="primary" icon={Images} onClick={() => setReviewing(true)}>{t('Check photos ({count})', { count: pending.length })}</Button>}
    <Button icon={Download} disabled={state.busy || !passed || !series.counts.to_print} onClick={() => { void download() }}>{t('Download for printing')}</Button>
  </div>}>
    {!passed && series.counts.to_print > 0 && <p className="muted">{t('Printing files are ready after {date}: until then students can change names and photos.', { date: formatDate(series.details_deadline, locale, { dateStyle: 'medium', timeStyle: 'short' }) })}</p>}
    {!orders.length ? <Empty icon={CreditCard} title={t('No orders yet')} /> : <>
      <div className="order-filters" role="group" aria-label={t('Filter orders')}>
        <button type="button" aria-pressed={!group} onClick={() => setGroup('')}>{t('All')} <b>{orders.length}</b></button>
        {orderGroups.filter(key => series.counts[key] || key === group).map(key => <button type="button" key={key} data-alert={urgent.includes(key) || undefined} aria-pressed={group === key} onClick={() => { setGroup(key); setChosen([]) }}>{t(groupNames[key])} <b>{series.counts[key]}</b></button>)}
      </div>
      {selectable.length > 0 && <div className="bulk-bar">
        <label><input type="checkbox" checked={selected.length > 0 && selected.length === selectable.length} onChange={event => setChosen(event.target.checked ? selectable.map(order => order.id) : [])} />{t('Select all')}</label>
        <span role="status">{t('Selected: {count}', { count: selected.length })}</span>
        {steps.map(step => <Button key={step} disabled={state.busy} onClick={() => setConfirming(step)}>{t(stepNames[step])} ({ready(step).length})</Button>)}
        {selected.length > 0 && !steps.length && <small>{t('The selected orders are waiting for something else first.')}</small>}
      </div>}
      {state.error !== undefined && state.notice}
      {exported && <p role="status">{exported}</p>}
      {outcome && <div role="status"><p>{t(stepNames[outcome.step])}: {t('done {count}', { count: outcome.done })}{outcome.failed.length > 0 && `, ${t('not done {count}', { count: outcome.failed.length })}`}</p>
        {outcome.failed.length > 0 && <ul className="bulk-failures">{outcome.failed.map(row => <li key={row.name}>{row.name}: {t(row.message)}</li>)}</ul>}</div>}
      <ul className="order-rows">{rows.map(order => <SeriesOrder key={order.id} order={order} account={account} deadlinePassed={passed} done={changed}
        selected={selected.includes(order)} select={on => setChosen(previous => on ? [...previous, order.id] : previous.filter(id => id !== order.id))} />)}</ul>
      {!rows.length && <p className="muted" role="status">{t('No orders here.')}</p>}
    </>}
    {series.counts.handed_over > 0 && <p className="muted">{t('Handing a card over does not switch it on. Activation is a separate step in the registry.')} <a href="/admin/cards/registry?kind=physical&status=production">{t('Open the registry')}</a></p>}
    {confirming && <Dialog title={t(stepNames[confirming])} close={() => setConfirming(undefined)}>
      <p>{t('Orders: {count}', { count: ready(confirming).length })}</p>
      <p className="muted">{confirming === 'printed' ? t('The students get a message that the card can be picked up.') : confirming === 'delivered' ? t('This does not activate the cards.') : t('The blank cards are bought and wait for their chip UID.')} {t('This cannot be undone.')}</p>
      <div className="dialog-actions"><Button onClick={() => setConfirming(undefined)}>{t('Cancel')}</Button><Button variant="primary" icon={Check} onClick={() => { void advance(confirming) }}>{t('Confirm')}</Button></div>
    </Dialog>}
  </Panel>
}

function KeyBackup({ account }: { account: string }) {
  const t = useT()
  const state = useAction()
  const [page, setPage] = useState<{ number: number; cursor: string | null; complete: boolean }>({ number: 1, cursor: null, complete: false })
  const restart = () => setPage({ number: 1, cursor: null, complete: false })
  return <details className="panel"><summary>{t('Encrypted key backup')}</summary>
    <p className="muted">{t('Paste the operator’s RSA public key. Each download contains up to 100 encrypted records. Download every page until complete. Never paste a private key.')}</p>
    <Form submit={form => { void state.run(async () => {
      const result = await api<Record<string, unknown>>(`${base}/keys/backup`, 'POST', { public_key_pem: form.get('public_key_pem'), cursor: page.cursor, limit: 100 }, account)
      save(new Blob([JSON.stringify(result)], { type: 'application/json' }), `21id-encrypted-key-backup-page-${page.number}.json`)
      const cursor = typeof result.cursor === 'string' ? result.cursor : null
      setPage({ number: page.number + 1, cursor, complete: !cursor })
    }) }}>
      <label>{t('Operator public key · PEM')}<textarea name="public_key_pem" required minLength={64} maxLength={16384} onChange={restart} /></label>
      <Button type="submit" disabled={state.busy || page.complete}>{page.cursor ? t('Download encrypted page {page}', { page: page.number }) : t('Download encrypted backup · page 1')}</Button>
      {page.complete && <><p role="status">{t('All encrypted pages downloaded.')}</p><Button onClick={restart}>{t('Start a new backup')}</Button></>}
      {state.error !== undefined && state.notice}
    </Form>
  </details>
}

export function CardSeries({ account }: { account: string }) {
  const t = useT()
  const { locale } = useLocale()
  const [search, setSearch] = useSearchState()
  const query = useMemo(() => new URLSearchParams(search), [search])
  const id = query.get('series') ?? ''
  const creating = query.has('new')
  const list = useResource<AdminSeries[]>(`${base}/series`, account)
  const orders = useResource<AdminOrder[]>(id ? `${base}/orders?series_id=${encodeURIComponent(id)}` : '', account)
  const changed = () => { list.reload(); orders.reload() }
  const series = list.data?.find(row => row.id === id)
  useEffect(() => { document.querySelector('.series-page')?.scrollIntoView?.({ block: 'nearest' }) }, [id, creating])
  const open = (key: string) => setSearch(key ? `series=${encodeURIComponent(key)}` : '')
  const back = <button type="button" className="back-link plain-link" onClick={() => open('')}><ArrowLeft size={17} aria-hidden />{t('All series')}</button>

  return <div className="series-page"><Loaded resource={list}>{rows => id ? <>
    {back}
    {!series ? <Failure error={new Error('This series does not exist.')} /> : <>
      <SeriesHead key={series.id} series={series} account={account} changed={changed} />
      <Loaded resource={orders}>{found => <Orders key={series.id} series={series} orders={found} account={account} changed={changed} />}</Loaded>
    </>}
  </> : creating ? <>{back}<CreateSeries account={account} last={rows[0]} cancel={() => open('')} created={key => { list.reload(); open(key) }} /></> : <>
    <Panel title={t('Card series')} action={<Button variant="primary" icon={Plus} onClick={() => setSearch('new=1')}>{t('New series')}</Button>}>
      {!rows.length ? <Empty icon={CreditCard} title={t('No series yet')}>{t('Create a series, then share its link with students.')}</Empty> : <ul className="item-list series-list">{rows.map(row => <li className="list-row" key={row.id}>
        <span className="tile-icon"><CreditCard size={19} aria-hidden /></span>
        <div className="row-copy"><strong><a href={`/admin/cards/series?series=${row.id}`}>{row.name}</a></strong>
          <span>{t('{left} of {limit} left', { left: row.left, limit: row.limit })} · {price(row.price_tiyin, locale)} · {t('until {date}', { date: formatDate(row.details_deadline, locale) })}</span></div>
        <div className="row-actions">{urgent.filter(key => row.counts[key]).map(key => <span className="chip sensitive" key={key}>{t(groupNames[key])}: {row.counts[key]}</span>)}<StateChip state={row.state} /></div>
      </li>)}</ul>}
    </Panel>
    <KeyBackup account={account} />
  </>}</Loaded></div>
}
