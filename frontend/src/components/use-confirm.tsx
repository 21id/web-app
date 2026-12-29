import { useState } from 'react'
import { useT } from '../i18n'
import { Button, Dialog } from './ui'

/** A yes-or-no question asked in the page: a browser can suppress window.confirm, and the click would do nothing. */
export function useConfirm() {
  const t = useT()
  const [asked, setAsked] = useState<{ question: string; yes: () => void }>()
  const close = () => setAsked(undefined)
  return {
    ask: (question: string, yes: () => void) => setAsked({ question, yes }),
    dialog: asked && <Dialog title={t('Confirm')} close={close}>
      <p>{asked.question}</p>
      <div className="dialog-actions"><Button onClick={close}>{t('Cancel')}</Button><Button variant="danger" onClick={() => { close(); asked.yes() }}>{t('Confirm')}</Button></div>
    </Dialog>,
  }
}
