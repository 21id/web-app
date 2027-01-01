import { useState } from 'react'
import { api } from '../../api'
import { ErrorMessage, Panel, Row, Switch } from '../../components/ui'
import { useT } from '../../i18n'
import { useResource } from './shared'
import { ScanFace } from 'lucide-react'

/** Whether a face alone signs a student in at a 21ID screen. */
export function ScreenFaceSetting({ account }: { account: string }) {
  const t = useT()
  const row = useResource<{ screen_face_alone: boolean }>('/admin/security', account)
  const [saved, setSaved] = useState<boolean>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const on = saved ?? row.data?.screen_face_alone ?? false
  async function change(value: boolean) {
    setBusy(true)
    setError('')
    try {
      await api('/admin/security', 'PUT', { screen_face_alone: value }, account)
      setSaved(value)
    } catch (reason) {
      setError((reason as Error).message)
    }
    setBusy(false)
  }
  return <Panel title={t('Security')}>
    <ul className="item-list">
      <Row icon={ScanFace} title={t('Face alone signs in at screens')} detail={t('Off: the student also approves in Telegram. Only turn it on if you accept that a printed photo can pass.')}>
        <Switch label={t('Face alone signs in at screens')} on={on} disabled={!row.data || busy} change={value => { void change(value) }} />
      </Row>
    </ul>
    <p className="muted">{t('In a simulation a tilted printed photo passed 8 of 20 times. Real spoofs were not tested.')}</p>
    {error && <ErrorMessage>{error}</ErrorMessage>}
  </Panel>
}
