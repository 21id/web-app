import { ExternalLink, Globe2 } from 'lucide-react'
import { QRCodeSVG } from 'qrcode.react'
import { useT } from '../i18n'
import { settingsHref } from '../settings-routes'
import { Dialog } from './ui'
import './public-qr-dialog.css'

/** The student's own QR: a link to their public profile, or the way to publish one. */
export function PublicQrDialog({ nickname, photo, url, close }: { nickname: string; photo?: string; url: string | null; close: () => void }) {
  const t = useT()
  return <Dialog title={t('Share public profile')} className="public-qr-dialog" close={close}>
    {!url ? <>
      <p className="muted">{t('Nobody can open this page yet.')} {t('People see “Profile not found” until you publish it.')}</p>
      <a className="button primary" href={settingsHref('public-profile')}><Globe2 size={17} aria-hidden />{t('Publish profile')}</a>
    </> : <>
      <div className="public-share-qr">
        <QRCodeSVG value={url} size={248} marginSize={4} level="H" title={t('Public profile QR for {name}', { name: nickname })}
          imageSettings={photo ? { src: photo, width: 44, height: 44, excavate: true } : undefined} />
      </div>
      <a href={url} className="button primary" target="_blank" rel="noopener noreferrer"><ExternalLink size={17} aria-hidden />{t('Open in a new tab')}</a>
    </>}
  </Dialog>
}
