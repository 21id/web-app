import { useRef, useState } from 'react'
import { Contact, CreditCard, Plus } from 'lucide-react'
import { api } from '../../api'
import { apiPath, decision, needsReason, readQuery, registryFilterKeys, writeQuery } from '../../api-admin'
import type { EventRow } from '../../api-admin'
import { Button, Dialog, Empty, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { paymentLabel, statusLabel } from '../../card-orders'
import { focusIfLost, Form, Loaded, Log, Pager, ReasonDialog, useAction, useRefreshCounts, useResource, useSearchState, words } from './shared'

type CardRow = {
  id: string
  application_id: string | null
  user_id?: string | null
  name: string
  surname: string
  nickname: string
  campus: string
  wave?: string | null
  document: string | null
  status: string
  payment_status: string
  legacy: boolean
  actions: string[]
  revision?: string
  card_status?: string
  order_id?: string | null
}
type CardDetail = CardRow & { photo_url: string | null; card_type: string | null; technology: string | null; uid: string | null; provisioned: boolean; history: EventRow[] }

const cardStates: Record<string, string> = { submitted: 'Application submitted', approved: 'Approved', production: 'In production', issued: 'Issued', active: 'Active', rejected: 'Rejected', revoked: 'Revoked' }
const nextSteps = ['approve', 'produce', 'provision', 'issue', 'activate']
const capitalized = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/** Why the card cannot move on from here; empty when a button offers the next step or nothing is left to do. */
function missingStep({ actions, card_status, order_id, status, provisioned }: CardDetail) {
  if (actions.some(action => nextSteps.includes(action)) || !['approved', 'production', 'issued'].includes(card_status ?? '')) return ''
  if (order_id && status === 'reserved') return 'The order is not paid yet.'
  if (order_id && status !== 'delivered' && status !== 'cancelled') return 'The paid order is not finished. In Series: buy the card, prepare its chip, print it and hand it over.'
  if (!provisioned && card_status !== 'approved') return 'The chip of this card has no key, so it cannot be issued.'
  return card_status === 'approved' ? 'Waiting for the student to order a card in a series.' : ''
}
type Registry = { rows: CardRow[]; total: number; offset: number; limit: number }
const limit = 25
const statuses = ['pending', 'submitted', 'approved', 'production', 'issued', 'active', 'rejected', 'revoked', 'all']

function CardActions({ account, card, uid, done, changed }: { account: string; card: CardRow; uid?: string | null; done: () => void; changed: () => void }) {
  const t = useT()
  const state = useAction(changed)
  const [asking, setAsking] = useState('')
  async function send(action: string, reason = '', value?: string) {
    const body = decision(action, reason)
    if (!body) return
    setAsking('')
    if (await state.run(() => api(`/physical/${encodeURIComponent(card.application_id!)}`, 'POST', { action, ...body, ...(value ? { uid: value } : {}), ...(action === 'approve' || action === 'reject' ? { revision: card.revision } : {}) }, account))) done()
  }
  if (!card.application_id || !card.actions.length) return state.notice
  const question = () => capitalized(t('{action} card for {name}?', { action: t(asking), name: card.nickname }))
  return <>
    <div className="manage-actions">
      {card.actions.map(action => <Button key={action} disabled={state.busy} variant={action === 'approve' ? 'primary' : needsReason(action) ? 'danger' : 'secondary'} onClick={() => setAsking(action)}><span className="cap">{t(action)}</span></Button>)}
    </div>
    {asking === 'produce' ? <Dialog title={t('Start production')} close={() => setAsking('')}>
      <Form submit={form => void send('produce', '', String(form.get('uid')))}>
        <label>{t('Card UID')}<input name="uid" required pattern="04[0-9A-Fa-f]{12}" placeholder={t('04 + 12 hex digits')} defaultValue={uid || ''} /></label>
        <Button type="submit" variant="primary">{t('Start production')}</Button>
      </Form>
    </Dialog> : needsReason(asking) ? <ReasonDialog title={question()} confirm={t(asking)} close={() => setAsking('')} submit={reason => void send(asking, reason)} />
      // In the page, not window.confirm: a browser can suppress that and the click would do nothing.
      : asking && <Dialog title={question()} close={() => setAsking('')}>
        <div className="dialog-actions">
          <Button onClick={() => setAsking('')}>{t('Cancel')}</Button>
          <Button variant="primary" onClick={() => void send(asking)}><span className="cap">{t(asking)}</span></Button>
        </div>
      </Dialog>}
    {state.notice}
  </>
}

function CardDetails({ account, card, done }: { account: string; card: CardRow; done: () => void }) {
  const t = useT()
  const resource = useResource<CardDetail>(`/admin/card-registry/${encodeURIComponent(card.application_id!)}`, account)
  return <Loaded resource={resource}>{detail => <div className="manage-block">
    <div className="print-preview">
      {detail.photo_url ? <img src={detail.photo_url} alt={t('Approved print portrait')} /> : <Contact size={48} aria-hidden />}
      <div>
        <strong>{detail.name} {detail.surname}</strong>
        <p>{detail.nickname} · {detail.campus}</p>
        <p>{[detail.card_type, detail.document].filter(Boolean).join(' · ')}</p>
      </div>
    </div>
    <p>{[detail.technology, detail.uid || t('UID pending')].filter(Boolean).join(' · ')}</p>
    {cardStates[detail.card_status ?? ''] && <p>{t('Card: {state}', { state: t(cardStates[detail.card_status!]) })}</p>}
    {missingStep(detail) && <p className="notice">{t(missingStep(detail))} {detail.order_id && <a href="/admin/cards/series">{t('Open Series')}</a>}</p>}
    <CardActions account={account} card={detail} uid={detail.uid} done={() => { resource.reload(); done() }} changed={resource.reload} />
    <Log rows={detail.history} />
  </div>}</Loaded>
}

function CardItem({ account, card, done }: { account: string; card: CardRow; done: () => void }) {
  const t = useT()
  const [open, setOpen] = useState(false)
  const status = statusLabel(t, card.status)
  const payment = card.legacy ? t('No online payment recorded') : paymentLabel(t, card)
  return <Panel>
    <div className="manage-line">
      <span className="management-copy">
        {card.user_id ? <a className="text-button" href={`/admin/students/${encodeURIComponent(card.user_id)}`}>{card.nickname}</a> : <strong>{card.nickname}</strong>}
        <small>{[[card.name, card.surname].filter(Boolean).join(' '), card.campus, card.wave, card.document || t('Number pending')].filter(Boolean).join(' · ')}</small>
      </span>
      <span className="chip">{status}</span>
      {payment !== status && <span className="chip">{payment}</span>}
    </div>
    {card.application_id && <div><Button aria-expanded={open} onClick={() => setOpen(!open)}>{open ? t('Hide details') : t('Review details')}</Button></div>}
    {open && card.application_id && <CardDetails account={account} card={card} done={done} />}
  </Panel>
}

function OffsetPager({ page, go }: { page: Registry; go: (offset: number) => void }) {
  return <Pager previous={page.offset ? () => go(Math.max(0, page.offset - limit)) : undefined}
    next={page.offset + limit < page.total ? () => go(page.offset + limit) : undefined} />
}

export function CardReview({ account }: { account: string }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const [offset, setOffset] = useState(0)
  const resource = useResource<Registry>(`/admin/card-registry?kind=applications&status=pending&offset=${offset}&limit=${limit}`, account)
  const summary = useRef<HTMLParagraphElement>(null)
  // The decided row leaves the queue, so focus goes to the queue's count.
  const done = () => { focusIfLost(summary.current); resource.reload(); refresh() }
  return <Loaded resource={resource}>{page => <>
    <p ref={summary} tabIndex={-1} className="muted" role="status">{t('Records: {count}', { count: page.total })}</p>
    {page.rows.map(card => <CardItem key={card.id} account={account} card={card} done={done} />)}
    {!page.rows.length && <Panel><Empty icon={CreditCard} title={t('Nothing to review.')} /></Panel>}
    <OffsetPager page={page} go={setOffset} />
  </>}</Loaded>
}

export function CardRegistry({ account }: { account: string }) {
  const t = useT()
  const refresh = useRefreshCounts()
  const [search, setSearch] = useSearchState()
  const { filters } = readQuery(search, registryFilterKeys)
  const kind = filters.kind || 'applications'
  const offset = Number(filters.offset) || 0
  const resource = useResource<Registry>(apiPath('/admin/card-registry', { ...filters, kind, status: filters.status || 'all', offset: String(offset), limit: String(limit) }), account)
  return <>
    <Panel title={t('Card registry')}>
      <Form key={search} className="form manage-filters" submit={form => setSearch(writeQuery(Object.fromEntries(registryFilterKeys.filter(key => key !== 'offset').map(key => [key, String(form.get(key) || '').trim()]))))}>
        <label className="manage-wide">{t('Search')}<input name="q" type="search" defaultValue={filters.q} maxLength={64} /></label>
        <label>{t('Type')}<select name="kind" defaultValue={kind}><option value="applications">{t('Applications')}</option><option value="digital">{t('Digital cards')}</option><option value="physical">{t('Physical cards')}</option></select></label>
        <label>{t('Status')}<select name="status" defaultValue={filters.status || 'all'}>{statuses.map(value => <option key={value} value={value}>{value === 'all' ? t('All') : t(words(value))}</option>)}</select></label>
        <label>{t('Campus')}<input name="campus" defaultValue={filters.campus} maxLength={80} /></label>
        <label>{t('Wave')}<input name="wave" defaultValue={filters.wave} maxLength={80} /></label>
        <label>{t('Program')}<select name="parallel" defaultValue={filters.parallel}><option value="">{t('All')}</option><option value="core">{t('Core program')}</option><option value="intensive">{t('Intensive')}</option></select></label>
        <label>{t('Tribe')}<input name="tribe" defaultValue={filters.tribe} maxLength={120} /></label>
        <label>{t('Created from')}<input name="created_from" type="date" defaultValue={filters.created_from} /></label>
        <label>{t('Created to')}<input name="created_to" type="date" defaultValue={filters.created_to} /></label>
        <Button type="submit" variant="primary">{t('Search')}</Button>
      </Form>
    </Panel>
    <Loaded resource={resource}>{page => <>
      <p className="muted" role="status">{t('Records: {count}', { count: page.total })}</p>
      {page.rows.map(card => <CardItem key={card.id} account={account} card={card} done={() => { resource.reload(); refresh() }} />)}
      {!page.rows.length && <Panel><Empty icon={CreditCard} title={t('No records in this view.')} /></Panel>}
      <OffsetPager page={page} go={next => setSearch(writeQuery({ ...filters, offset: next ? String(next) : '' }))} />
    </>}</Loaded>
  </>
}

type CardSettings = {
  campuses: { name: string; number: number; code: string }[]
  waves: { campus: string; wave: string; number: number; cards: number; editable: boolean }[]
  missing: { campus: string; wave: string; students: number }[]
}
type Draft = { campus: string; code: string; wave: string; number: string }

export function CardSetup({ account }: { account: string }) {
  const t = useT()
  const resource = useResource<CardSettings>('/admin/card-settings', account)
  const state = useAction()
  const [draft, setDraft] = useState<Draft>({ campus: '', code: '', wave: '', number: '' })
  return <Loaded resource={resource}>{data => {
    const edit = (campus: string, wave: string, number = '') => setDraft({ campus, wave, number, code: data.campuses.find(item => item.name === campus)?.code ?? '' })
    return <>
      <Panel title={t('Waves without a number')}>
        <p className="muted">{t('Students in these waves cannot get a card yet.')}</p>
        {data.missing.length ? <dl className="management-pairs">{data.missing.map(row => <div key={row.campus + '/' + row.wave}>
          <dt>{row.campus} · {row.wave} · {t('{count} students', { count: row.students })}</dt>
          <dd><a className="text-button" href="#wave-form" onClick={() => edit(row.campus, row.wave)}>{t('Set up')}</a></dd>
        </div>)}</dl> : <p>{t('Every detected wave is set up.')}</p>}
      </Panel>
      <Panel title={t('Configure a wave')}>
        <p className="muted">{t('Use the campus and wave recorded by School 21. A wave number can change only while no card uses it.')} {t('Only core-program waves are numbered; intensive students get 000.')}</p>
        <form id="wave-form" className="form" onSubmit={event => {
          event.preventDefault()
          void state.run(async () => {
            await api('/admin/card-settings/waves', 'POST', { ...draft, number: Number(draft.number) }, account)
            setDraft({ campus: '', code: '', wave: '', number: '' })
            resource.reload()
          })
        }}>
          {([['campus', 'Campus', { maxLength: 80 }], ['code', 'Campus code', { pattern: '[A-Z]{3}', maxLength: 3, placeholder: 'TAS' }], ['wave', 'Wave', { maxLength: 80 }], ['number', 'Wave number', { type: 'number', min: 1, max: 999 }]] as const).map(([key, label, props]) =>
            <label key={key}>{t(label)}<input {...props} name={key} required value={draft[key]} onChange={event => setDraft({ ...draft, [key]: event.target.value })} /></label>)}
          <Button type="submit" disabled={state.busy} icon={Plus} variant="primary">{t('Save wave')}</Button>
        </form>
        {state.notice}
      </Panel>
      <Panel title={t('Campuses and waves')}>
        {data.campuses.length ? data.campuses.map(({ name, code, number }) => <div className="manage-block" key={name}>
          <h3>{name} · {code} · {String(number).padStart(2, '0')}</h3>
          <dl className="management-pairs">
            {data.waves.filter(wave => wave.campus === name).map(wave => <div key={wave.wave}>
              <dt>{wave.wave} · {String(wave.number).padStart(3, '0')}</dt>
              <dd>{t('{count} cards', { count: wave.cards })} {wave.editable && <a className="text-button" href="#wave-form" onClick={() => edit(name, wave.wave, String(wave.number))} aria-label={`${t('Edit')} ${wave.wave} · ${name}`}>{t('Edit')}</a>}</dd>
            </div>)}
          </dl>
        </div>) : <p className="muted">{t('No campuses configured.')}</p>}
      </Panel>
    </>
  }}</Loaded>
}
