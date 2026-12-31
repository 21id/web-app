import { House } from 'lucide-react'
import { Heading } from '../components/ui'
import { useT } from '../i18n'

export function NotFound() {
  const t = useT()
  return <>
    <Heading title={t('Page not found')} subtitle={t('Check the address, or start again from the home page.')} />
    <a className="button primary" href="/"><House size={17} aria-hidden />{t('Go to Home')}</a>
  </>
}
