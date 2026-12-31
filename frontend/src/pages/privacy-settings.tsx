import { useEffect, useRef, useState } from 'react'
import { Database, Trash2 } from 'lucide-react'
import { api } from '../api'
import type { Deletion } from '../api-deletion'
import { AppOffers } from '../components/app-offers'
import { ExportData } from '../components/data-export'
import { DeleteAccount } from '../components/delete-account'
import { Button, ErrorMessage, Panel, Row } from '../components/ui'
import { useLocale, useT } from '../i18n'
import { formatDate } from '../dates'
import { ConnectedApps } from './connected-apps'
import './account-data.css'

function DataPanel({ account, deletion, changed }: Props) {
  const t = useT()
  const { locale } = useLocale()
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => { if (location.hash === '#data') panel.current?.scrollIntoView({ block: 'start' }) }, [])
  const scheduled = deletion?.state === 'scheduled'

  async function keep() {
    setError('')
    try {
      await api('/me/deletion', 'DELETE', undefined, account)
      changed({ ...deletion!, state: 'none', requested_at: null, scheduled_for: null })
    } catch (problem) {
      setError((problem as Error).message)
    }
  }

  return <div id="data" ref={panel}>
    <Panel title={t('Your data and account')}>
      <ul className="item-list">
        <Row icon={Database} title={t('Your data')} detail={t('Download a ZIP with your data as JSON and your photos. It does not include passwords, keys or the Face ID template (the file says whether one is stored).')}>
          <ExportData account={account} />
        </Row>
        <Row icon={Trash2} title={t('Delete account')} detail={scheduled ? t('Deletion scheduled for {date}.', { date: formatDate(deletion.scheduled_for ?? '', locale, { dateStyle: 'long', timeStyle: 'short' }) })
          : t('Deletes your 21ID account and the data you gave 21ID. Your School 21 record (nickname, campus, wave) stays, because it is open data.')}>
          {scheduled ? <Button variant="primary" onClick={() => { void keep() }}>{t('Keep my account')}</Button>
            : <Button variant="danger" onClick={() => setDeleting(true)}>{t('Delete my account')}</Button>}
        </Row>
      </ul>
      <ErrorMessage>{error}</ErrorMessage>
    </Panel>
    {deleting && <DeleteAccount account={account} changed={changed} close={() => setDeleting(false)} />}
  </div>
}

interface Props { account: string; deletion?: Deletion; changed: (deletion: Deletion) => void }

/** Apps and privacy: what apps may do, and the student's data. A link to the data comes first.
 * Scheduling and cancelling a deletion change what apps may do, so the list is loaded anew. */
export function PrivacySettings(props: Props) {
  const data = <DataPanel {...props} />
  const first = location.hash === '#data'
  return <>
    <AppOffers account={props.account} />
    {first && data}
    <ConnectedApps key={props.deletion?.state ?? 'none'} account={props.account} />
    {!first && data}
  </>
}
