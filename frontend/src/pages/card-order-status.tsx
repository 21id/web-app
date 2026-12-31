import { useState } from 'react'
import { Check, Circle, CircleAlert, CircleDot, ExternalLink, ImagePlus } from 'lucide-react'
import { api } from '../api'
import type { Student } from '../api'
import { paymentLabel, price, secureLink, unconfirmed } from '../card-orders'
import type { CardDraft, CardOrder, StepName, TimelineStep } from '../card-orders'
import { Button, Dialog, Panel } from '../components/ui'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import { PrintPreview } from './card-preview'
import { CardPhotoDialog } from './card-photo'
import { OfferLink } from './card-landing'

const doneNames: Record<StepName, string> = { ordered: 'Ordered', paid: 'Paid', photo: 'Photo accepted', printed: 'Printed', handed_over: 'Handed over', cancelled: 'Cancelled' }
const waitingNames: Record<StepName, string> = { ordered: 'Ordered', paid: 'Payment', photo: 'Photo check', printed: 'Printing', handed_over: 'Handover', cancelled: 'Cancelled' }
const icons = { done: Check, current: CircleDot, todo: Circle, problem: CircleAlert }

function StepRow({ step, order }: { step: TimelineStep; order: CardOrder }) {
  const t = useT()
  const { locale } = useLocale()
  const time = (value: string) => formatDate(value, locale, { dateStyle: 'medium', timeStyle: 'short' })
  const Icon = icons[step.state]
  const note = step.state === 'done' ? step.at && time(step.at)
    : step.state === 'problem' ? t('Not accepted: {reason}', { reason: order.photo_reason || t('No reason given.') })
      : step.state === 'todo' ? ''
        : step.step === 'paid' ? unconfirmed(order) ? t('Payment status unconfirmed') : order.expires_at && t('Pay before {date}', { date: time(order.expires_at) })
          : step.step === 'photo' ? t('We are checking your photo.')
            : step.step === 'printed' ? order.details_deadline && new Date(order.details_deadline).getTime() > Date.now() ? t('Printing starts after {date}', { date: time(order.details_deadline) }) : t('Your card is being printed.')
              : step.step === 'handed_over' ? t('Pick it up at {campus}', { campus: order.pickup_campus }) : ''
  return <li data-state={step.state} aria-current={step.state === 'current' || step.state === 'problem' ? 'step' : undefined}>
    <span className="timeline-dot"><Icon size={15} strokeWidth={2.6} aria-hidden /></span>
    <span><strong>{t(step.state === 'done' ? doneNames[step.step] : waitingNames[step.step])}</strong>{note && <small>{note}</small>}</span>
  </li>
}

export type Run = (action: () => Promise<unknown>) => Promise<boolean>

export function OrderStatus({ order, student, rules, active, busy, run, changePhoto }: {
  order: CardOrder; student: Student; rules?: CardDraft['photo_rules']; busy: boolean; run: Run
  /** The card itself was switched on by an administrator after the handover. */
  active: boolean
  changePhoto: (draft: CardDraft) => Promise<void>
}) {
  const t = useT()
  const { locale } = useLocale()
  const [asking, setAsking] = useState<'cancel' | 'photo'>()
  const checkout = order.can_cancel ? secureLink(order.checkout_url) : undefined
  const receipt = secureLink(order.payment_view_url, true)
  const path = `/issuance/orders/${encodeURIComponent(order.id)}`
  const rejected = order.photo_status === 'rejected'
  return <Panel className="card-order" title={order.series_name || t('Physical card order')} action={<strong className="order-price">{price(order.price_tiyin, locale)}</strong>}>
    {order.needs_refund && <p className="notice" role="alert">{t('Your payment arrived after this order was cancelled. The order stays cancelled and an administrator has to return the money.')}</p>}
    {unconfirmed(order) && <p className="notice">{t('We could not confirm that a payment was created. Do not pay again. Ask an administrator to check this order.')}</p>}
    <div className="card-order-body">
      <div className="card-order-progress">
        <ol className="timeline">{order.timeline.map(step => <StepRow key={step.step} step={step} order={order} />)}</ol>
        <div className="order-actions">
          {rejected && order.can_change_details && rules && <Button variant="primary" icon={ImagePlus} disabled={busy} onClick={() => setAsking('photo')}>{t('Choose another photo')}</Button>}
          {checkout && <a className="button primary" href={checkout} target="_blank" rel="noopener noreferrer">{t('Continue to payment')}<ExternalLink size={15} aria-hidden /></a>}
          {order.can_cancel && <Button disabled={busy} onClick={() => { void run(() => api(`${path}/refresh`, 'POST', {}, student.id)) }}>{t('Check payment')}</Button>}
          {!rejected && order.can_change_details && rules && <Button icon={ImagePlus} disabled={busy} onClick={() => setAsking('photo')}>{t('Change photo')}</Button>}
          {receipt && <a className="button secondary" href={receipt} target="_blank" rel="noopener noreferrer">{t('Receipt')}<ExternalLink size={15} aria-hidden /></a>}
        </div>
      </div>
      {order.card && <div className="card-order-preview"><PrintPreview student={student} details={order.card} document={order.card.document} />
        {order.status === 'reserved' && <p className="muted">{t('The document number is assigned after payment.')}</p>}</div>}
    </div>
    {order.status === 'delivered' && <p className="muted" role="status">{active ? t('The card is active.') : t('You have the card. An administrator activates it separately; until then use the digital one.')}</p>}
    <footer className="card-order-foot">
      <span>{t('Payment')}: {paymentLabel(t, order)}</span>
      <span>{t('Pickup')}: {order.pickup_campus}</span>
      <OfferLink url={order.offer_url} version={order.offer_version} />
      {order.can_cancel && <button type="button" className="text-button order-cancel" disabled={busy} onClick={() => setAsking('cancel')}>{t('Cancel order')}</button>}
    </footer>
    {asking === 'photo' && rules && <CardPhotoDialog account={student.id} rules={rules} close={() => setAsking(undefined)}
      saved={async draft => { await changePhoto(draft); setAsking(undefined) }} />}
    {asking === 'cancel' && <Dialog title={t('Cancel this order?')} close={() => setAsking(undefined)}>
      <p className="muted">{t('Your place in the series becomes free for others. Do not pay on the old payment page afterwards: that money would have to be returned by an administrator.')}</p>
      <div className="dialog-actions"><Button onClick={() => setAsking(undefined)}>{t('Keep order')}</Button>
        <Button variant="danger" onClick={() => { setAsking(undefined); void run(() => api(`${path}/cancel`, 'POST', undefined, student.id)) }}>{t('Cancel order')}</Button></div>
    </Dialog>}
  </Panel>
}
