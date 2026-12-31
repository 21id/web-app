import { useEffect, useState } from 'react'
import { CreditCard } from 'lucide-react'
import { api, RequestError } from '../../api'
import { nextStep, paymentLabel, secureLink, statusLabel } from '../../card-orders'
import type { AdminOrder } from '../../card-orders'
import { Button, Checkbox, Dialog } from '../../components/ui'
import { useT } from '../../i18n'
import { Form, ReasonDialog, useAction } from './shared'

/** The server asks the payment provider first; an order without a confirmed payment needs the administrator's word instead. */
function CancelOrder({ order, account, done }: { order: AdminOrder; account: string; done: () => void }) {
  const t = useT()
  const action = useAction()
  const [asking, setAsking] = useState(false)
  const unknown = ['creating', 'unknown'].includes(order.payment_status)
  async function cancel(reason: string) {
    setAsking(false)
    await action.run(async () => {
      try {
        await api(`/admin/card-orders/${encodeURIComponent(order.id)}/cancel`, 'POST', { reason, ...(unknown && { confirm_unknown: true }) }, account)
      } catch (error) {
        // Refused because it is paid by now: show the order as it is.
        if (error instanceof RequestError && error.code === 'order_already_paid') done()
        throw error
      }
      done()
    })
  }
  return <>
    {order.status === 'reserved' && <Button variant="danger" disabled={action.busy} onClick={() => setAsking(true)}>{t('Cancel order')}</Button>}
    {asking && <ReasonDialog title={t('Cancel this order?')} confirm={t('Cancel order')} close={() => setAsking(false)} submit={reason => { void cancel(reason) }}
      note={unknown ? t('This order has no confirmed payment, so the provider cannot be asked.') : t('The payment provider is asked first. A paid order is not cancelled.')}>
      {unknown && <Checkbox name="confirm_unknown" required>{t('I checked with the payment provider: nobody paid for this order.')}</Checkbox>}
    </ReasonDialog>}
    {action.notice}
  </>
}

function RecoverPayment({ order, account, done }: { order: AdminOrder; account: string; done: () => void }) {
  const t = useT()
  const action = useAction()
  const [asking, setAsking] = useState<{ payment_uuid: string; merchant_match_reference: string }>()
  const attach = (body: { payment_uuid: string; merchant_match_reference: string }) => {
    setAsking(undefined)
    void action.run(async () => {
      await api(`/admin/issuance/orders/${encodeURIComponent(order.id)}/reconcile`, 'POST', { ...body, merchant_match_confirmed: true }, account)
      done()
    })
  }
  return <><Form submit={form => setAsking({ payment_uuid: String(form.get('payment_uuid')).trim(), merchant_match_reference: String(form.get('merchant_match_reference')).trim() })}>
    <h3>{t('Administrator-only ambiguous payment recovery')}</h3>
    <p className="muted">{t('Raw payment state')}: <code>{order.payment_status}</code>. {t('The reservation remains held. Use external merchant evidence that uniquely matches this order; equal amounts alone are not evidence. The server may reject recovery with a conflict. Never retry automatically or create a replacement payment.')}</p>
    <label>{t('Provider payment UUID')}<input name="payment_uuid" required pattern="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}" autoComplete="off" /></label>
    <label>{t('External merchant match evidence reference')}<textarea name="merchant_match_reference" required minLength={1} maxLength={500} /></label>
    <Checkbox name="merchant_match_confirmed" required>{t('I verified that external merchant evidence uniquely identifies this payment as belonging to this order.')}</Checkbox>
    <Button type="submit" disabled={action.busy}>{t('Confirm manual payment recovery')}</Button>
    {action.notice}
  </Form>
    {asking && <Dialog title={t('Confirm manual payment recovery')} close={() => setAsking(undefined)}>
      <p>{t('Attach this externally verified payment to order {id}? This is a privileged manual recovery decision.', { id: order.id })}</p>
      <div className="dialog-actions"><Button onClick={() => setAsking(undefined)}>{t('Cancel')}</Button><Button variant="danger" onClick={() => attach(asking)}>{t('Confirm')}</Button></div>
    </Dialog>}
  </>
}

function ChipAndKey({ order, account, done }: { order: AdminOrder; account: string; done: () => void }) {
  const t = useT()
  const action = useAction()
  const [key, setKey] = useState('')
  useEffect(() => {
    if (!key) return
    const hide = () => setKey('')
    const hidden = () => { if (document.hidden) hide() }
    const timer = window.setTimeout(hide, 20_000)
    document.addEventListener('visibilitychange', hidden)
    return () => { clearTimeout(timer); document.removeEventListener('visibilitychange', hidden) }
  }, [key])
  return <>
    {order.status === 'bought' && <Form submit={form => { void action.run(async () => { await api(`/admin/issuance/orders/${encodeURIComponent(order.id)}/prepare`, 'POST', { uid: form.get('uid') }, account); done() }) }}>
      <label>{t('Chip UID')}<input name="uid" required pattern="04[0-9a-fA-F]{12}" autoCapitalize="characters" autoComplete="off" spellCheck={false} placeholder={t('04 + 12 hex digits')} defaultValue={order.uid ?? ''} /></label>
      <Button type="submit" disabled={action.busy}>{order.ready_to_print ? t('Chip is ready') : t('Prepare chip')}</Button>
    </Form>}
    {order.uid && order.status !== 'bought' && <p>{t('Chip UID')}: <code>{order.uid}</code></p>}
    <Button disabled={action.busy} onClick={() => { setKey(''); void action.run(async () => setKey((await api<{ key: string }>(`/admin/issuance/keys/${encodeURIComponent(order.application_id)}/reveal`, 'POST', {}, account)).key)) }}>{t('Reveal key · 20 seconds')}</Button>
    {key && <div role="status"><code>{key}</code> <Button onClick={() => setKey('')}>{t('Hide now')}</Button></div>}
    {action.notice}
  </>
}

/** Why the order waits, in the words of the person who has to act. */
function useWaiting() {
  const t = useT()
  return (order: AdminOrder, deadlinePassed: boolean) => {
    if (order.status !== 'bought' || nextStep(order, deadlinePassed)) return ''
    if (order.photo_status === 'pending') return t('Waiting: photo check')
    if (order.photo_status === 'rejected') return t('Waiting: new photo from the student')
    return order.ready_to_print ? t('Waiting: end of ordering') : t('Waiting: chip UID')
  }
}

export function SeriesOrder({ order, account, selected, select, deadlinePassed, done }: {
  order: AdminOrder; account: string; selected: boolean; select: (on: boolean) => void; deadlinePassed: boolean; done: () => void
}) {
  const t = useT()
  const waiting = useWaiting()(order, deadlinePassed)
  const paid = order.payment_status === 'paid'
  const unknown = order.status === 'reserved' && ['creating', 'unknown'].includes(order.payment_status)
  const receipt = secureLink(order.receipt_url)
  const name = [order.card?.name, order.card?.surname].filter(Boolean).join(' ')
  const student = <a href={`/admin/students/${encodeURIComponent(order.student.id)}`}>{order.student.nickname}</a>
  const photo = order.photo_status === 'pending' && paid ? t('Photo not checked') : order.photo_status === 'rejected' ? t('Photo rejected') : ''
  return <li>
    <div className="order-row">
      <input type="checkbox" aria-label={t('Select {name}', { name: order.student.nickname })} checked={selected} disabled={order.status === 'cancelled' || order.status === 'delivered' || !paid} onChange={event => select(event.target.checked)} />
      <span className="order-thumb">{order.card?.photo_url ? <img src={order.card.photo_url} alt="" loading="lazy" /> : <CreditCard size={20} aria-hidden />}</span>
      <div className="row-copy"><strong>{name || student}</strong>
        <span>{name && <>{student}{' · '}</>}{[order.pickup_campus, order.card?.document].filter(Boolean).join(' · ')}</span>
        {(waiting || photo) && <span>{waiting || photo}</span>}</div>
      <span className={`chip ${order.status === 'delivered' ? 'verified' : ''}`}>{order.status === 'reserved' || order.needs_refund ? paymentLabel(t, order) : statusLabel(t, order.status)}</span>
    </div>
    {order.needs_refund && <p className="notice" role="alert">{t('The money arrived after the cancellation. Return it to the student in the payment provider’s cabinet.')}</p>}
    {(order.status !== 'cancelled' || receipt) && <details className="order-more"><summary>{t('More')}</summary><div>
      <small>{t('Order')} {order.id}</small>
      {receipt && <a className="button secondary" href={receipt} target="_blank" rel="noreferrer">{t('Payment receipt')}</a>}
      {paid && order.status !== 'cancelled' && <ChipAndKey order={order} account={account} done={done} />}
      {order.status === 'delivered' && <p><a className="button secondary" href={`/admin/cards/registry?kind=physical&q=${encodeURIComponent(order.student.nickname)}`}>{t('Activate in the registry')}</a></p>}
      <CancelOrder order={order} account={account} done={done} />
      {unknown && <RecoverPayment order={order} account={account} done={done} />}
    </div></details>}
  </li>
}
