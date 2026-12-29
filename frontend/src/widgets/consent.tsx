import { useState } from 'react'
import { errorText } from '../api-platform'
import { Dialog } from '../components/ui'
import { useT } from '../i18n'
import { consentScopes, grantConsent } from '../mini/api'
import type { MiniScope } from '../mini/api'
import { Consent } from '../mini/consent'
import type { ConsentAccount } from '../mini/consent'
import '../mini/mini.css'
import type { WidgetCard } from './layout'

/** `needed`: ids of the widget's own permissions; `scopes`: everything its app asks for. */
export interface Asking { widget: WidgetCard; needed: string[]; scopes: MiniScope[] }

/** The app's own consent screen: a widget uses the access the student gives to its app. */
export function WidgetConsent({ asking, account, student, granted, close }: {
  asking: Asking; account: string; student: ConsentAccount; granted: () => void; close: () => void
}) {
  const t = useT()
  const { widget } = asking
  const [scopes, setScopes] = useState(asking.scopes)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function agree(chosen: string[]) {
    setBusy(true)
    setError('')
    try {
      await grantConsent(widget.app.id, chosen, scopes.map(scope => scope.id), account)
      granted()
    } catch (failure) {
      const fresh = consentScopes(failure)
      if (fresh) setScopes(fresh)
      setError(fresh ? 'The app changed what it asks for. Check the list again.' : errorText(failure))
      setBusy(false)
    }
  }
  return <Dialog title={widget.title} close={close} className="widget-consent">
    <Consent key={scopes.map(scope => scope.id).join()} account={student} scopes={scopes} busy={busy} error={error} host={URL.parse(widget.frame_url)?.host ?? ''}
      app={{ ...widget.app, description: '', url: '', position: 0, test: false, consent: 'required' }} action={t('Allow and add')} needed={asking.needed}
      agree={chosen => { void agree(chosen) }} cancel={close} />
  </Dialog>
}
