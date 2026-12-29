import { Plus } from 'lucide-react'
import { Button } from '../../components/ui'
import { useT } from '../../i18n'
import { useConfirm } from '../../components/use-confirm'
import { Form } from './shared'

export function Managers({ names, busy, run, path }: { names: string[]; busy: boolean; run: (url: string, body: unknown) => Promise<boolean>; path: string }) {
  const t = useT()
  const confirm = useConfirm()
  return <div className="manage-block">
    <h3>{t('Managers')}</h3>
    {names.map(name => <div className="manage-line" key={name}>
      {name}
      <Button disabled={busy} onClick={() => confirm.ask(t('Remove manager {name}?', { name }), () => { void run(path, { nickname: name, remove: true }) })}>{t('Remove')}</Button>
    </div>)}
    <Form submit={form => void run(path, { nickname: form.get('nickname') })}>
      <label>{t('School nickname or @Telegram username')}<input required name="nickname" maxLength={33} /></label>
      <Button type="submit" icon={Plus} disabled={busy}>{t('Assign manager')}</Button>
    </Form>
    {confirm.dialog}
  </div>
}
