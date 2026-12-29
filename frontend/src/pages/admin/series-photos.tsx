import { useEffect, useRef, useState } from 'react'
import { Check, X } from 'lucide-react'
import { api } from '../../api'
import type { AdminOrder } from '../../card-orders'
import { Button, Panel } from '../../components/ui'
import { useT } from '../../i18n'
import { useAction } from './shared'

const reasons = ['The face is not fully visible.', 'The background is not plain.', 'The photo is blurred or too dark.', 'Take off the hat or dark glasses.', 'This is not a photo of the student.']

/** One photo at a time; a decision brings up the next one. */
export function PhotoReview({ orders, account, decided, close }: { orders: AdminOrder[]; account: string; decided: () => void; close: () => void }) {
  const t = useT()
  const state = useAction(decided)
  const [skipped, setSkipped] = useState<string[]>([])
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const heading = useRef<HTMLHeadingElement>(null)
  const queue = orders.filter(order => !skipped.includes(order.id))
  const order = queue[0]
  useEffect(() => { setRejecting(false); setReason(''); heading.current?.focus() }, [order?.id])
  const decide = (decision: 'approve' | 'reject') => state.run(async () => {
    await api(`/admin/issuance/orders/${encodeURIComponent(order.id)}/photo`, 'POST', { decision, revision: order.revision, ...(decision === 'reject' ? { reason: reason.trim() } : {}) }, account)
    setSkipped(previous => [...previous, order.id])
    decided()
  })

  return <Panel title={t('Photo check')} action={<Button onClick={close}>{t('Back to orders')}</Button>}>
    {state.error !== undefined && state.notice}
    {!order ? <p className="muted" role="status">{t('All photos are checked.')}</p> : <div className="photo-review">
      {order.card?.photo_url ? <img src={order.card.photo_url} alt={t('Photo of {name}', { name: order.student.nickname })} /> : <p className="muted">{t('No photo.')}</p>}
      <div>
        <p className="muted" role="status">{t('{count} left to check', { count: queue.length })}</p>
        <h3 ref={heading} tabIndex={-1}>{[order.card?.name, order.card?.surname].filter(Boolean).join(' ')}</h3>
        <p className="muted">{[order.student.nickname, order.card?.campus].filter(Boolean).join(' · ')}</p>
        {!rejecting ? <div className="actions-row">
          <Button variant="primary" icon={Check} disabled={state.busy} onClick={() => { void decide('approve') }}>{t('Approve')}</Button>
          <Button variant="danger" icon={X} disabled={state.busy} onClick={() => setRejecting(true)}>{t('Reject')}</Button>
          <Button disabled={state.busy} onClick={() => setSkipped(previous => [...previous, order.id])}>{t('Skip')}</Button>
        </div> : <form className="form" onSubmit={event => { event.preventDefault(); if (reason.trim().length >= 4) void decide('reject') }}>
          <div className="reason-chips">{reasons.map(text => <button type="button" key={text} onClick={() => setReason(t(text))}>{t(text)}</button>)}</div>
          <label>{t('What the student has to fix')}<textarea required minLength={4} maxLength={240} rows={3} value={reason} onChange={event => setReason(event.target.value)} /><small>{t('The student gets this text from the bot. The order and the payment stay.')}</small></label>
          <div className="actions-row"><Button onClick={() => setRejecting(false)}>{t('Cancel')}</Button><Button type="submit" variant="danger" disabled={state.busy || reason.trim().length < 4}>{t('Reject photo')}</Button></div>
        </form>}
      </div>
    </div>}
  </Panel>
}
