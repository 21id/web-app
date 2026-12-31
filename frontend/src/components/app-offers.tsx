import { useCallback, useState } from 'react'
import { AppWindow } from 'lucide-react'
import { api } from '../api'
import type { AppOffer } from '../api-deletion'
import { useT } from '../i18n'
import { useResource } from '../pages/developer-ui'
import { Button, ErrorMessage, Panel, Row } from './ui'
import { useConfirm } from './use-confirm'

/** Apps whose owner asks this student to take over. Nothing is shown without one. */
export function AppOffers({ account }: { account: string }) {
  const t = useT()
  const offers = useResource(useCallback(() => api<{ items: AppOffer[] }>('/me/app-handovers', 'GET', undefined, account), [account]))
  const [error, setError] = useState('')
  const [accepted, setAccepted] = useState(false)
  const confirm = useConfirm()
  async function accept(id: string) {
    setError('')
    try {
      await api(`/me/app-handovers/${encodeURIComponent(id)}/accept`, 'POST', undefined, account)
      setAccepted(true)
    } catch (problem) {
      setError((problem as Error).message)
    }
    offers.reload()
  }
  if (!offers.data?.items.length && !accepted && !error && !offers.error) return null
  return <Panel title={t('App ownership offers')}>
    <ErrorMessage>{error || offers.error}</ErrorMessage>
    {accepted && <p role="status">{t('Its API keys were revoked and the client secret no longer works. Create new ones.')}</p>}
    <ul className="item-list">{offers.data?.items.map(offer => {
      const question = t('{owner} offers you the app {name}. You become its owner.', { owner: offer.owner, name: offer.name })
      return <Row key={offer.id} icon={AppWindow} title={offer.name} detail={question}>
        <Button onClick={() => confirm.ask(question, () => { void accept(offer.id) })}>{t('Accept')}</Button>
      </Row>
    })}</ul>
    {confirm.dialog}
  </Panel>
}
