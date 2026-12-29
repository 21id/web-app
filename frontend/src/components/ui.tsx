import { useEffect, useId, useLayoutEffect, useRef } from 'react'
import type { ButtonHTMLAttributes, ComponentProps, ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { useT } from '../i18n'
import logo from '../brand/logo/21id-blue.svg'
import { ArrowUpRight, Check, UserRound, X } from 'lucide-react'

export function Brand() {
  return <span className="brand"><img src={logo} alt="21ID" /></span>
}

export function Button({ children, icon: Icon, variant = 'secondary', className = '', type = 'button', ...props }:
  ButtonHTMLAttributes<HTMLButtonElement> & { icon?: LucideIcon; variant?: 'primary' | 'secondary' | 'danger' }) {
  return <button type={type} className={`button ${variant} ${className}`} {...props}>{Icon && <Icon size={17} aria-hidden />}{children}</button>
}

export function Jump({ href, children }: { href: string; children: ReactNode }) {
  return <a className="button secondary" href={href}>{children}<ArrowUpRight size={16} aria-hidden /></a>
}

export function Avatar({ url, nickname }: { url?: string; nickname: string }) {
  return <div className="avatar">{url ? <img src={url} alt="" /> : nickname ? nickname.slice(0, 2).toUpperCase() : <UserRound aria-hidden />}</div>
}

/** Names the tab, the history entry and the page for screen readers. */
export function useTitle(title: string) {
  useEffect(() => { document.title = title ? `${title} · 21ID` : '21ID' }, [title])
}

export function Heading({ title, subtitle, action }: { title: string; subtitle?: string; action?: ReactNode }) {
  useTitle(title)
  return <header className="page-heading"><div><h1>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>{action}</header>
}

export function Panel({ title, action, children, className = '' }: { title?: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>{(title || action) && <div className="panel-heading">{title && <h2>{title}</h2>}{action}</div>}{children}</section>
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return <div className="empty"><div className="tile-icon"><Icon size={21} aria-hidden /></div><strong>{title}</strong>{children && <p>{children}</p>}</div>
}

export function Row({ icon: Icon, title, detail, children }: { icon: LucideIcon; title: string; detail?: ReactNode; children?: ReactNode }) {
  return <li className="list-row"><div className="tile-icon"><Icon size={19} aria-hidden /></div><div className="row-copy"><strong>{title}</strong>{detail && <span>{detail}</span>}</div>{children && <div className="row-actions">{children}</div>}</li>
}

export function Dialog({ title, children, close, className = '', id }: { title: string; children: ReactNode; close: () => void; className?: string; id?: string }) {
  const t = useT()
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useLayoutEffect(() => {
    const dialog = ref.current
    const trigger = document.activeElement
    dialog?.showModal()
    return () => {
      dialog?.close()
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true })
    }
  }, [])
  return <dialog id={id} className={`dialog ${className}`} ref={ref} aria-labelledby={titleId} onCancel={event => { event.preventDefault(); close() }}>
    <header><h2 id={titleId}>{title}</h2><button className="icon-button" aria-label={t('Close')} onClick={close}><X size={21} /></button></header>
    {children}
  </dialog>
}

export function Checkbox({ children, ...props }: Omit<ComponentProps<'input'>, 'type' | 'children'> & { children: ReactNode }) {
  return <label className="check-row">
    <input type="checkbox" {...props} />
    <span className="check-control" aria-hidden><Check size={13} strokeWidth={2.8} /></span>
    <span className="check-label">{children}</span>
  </label>
}

/** A setting that is saved as soon as it is changed. */
export function Switch({ on, label, disabled, change }: { on: boolean; label: string; disabled?: boolean; change: (on: boolean) => void }) {
  return <button type="button" role="switch" className="switch" aria-checked={on} aria-label={label} disabled={disabled} onClick={() => change(!on)}><span aria-hidden /></button>
}

/** Translates by itself: server messages arrive as English source text. A text that is already translated stays as it is. */
export function ErrorMessage({ children }: { children: string }) {
  const t = useT()
  return children ? <p className="notice" role="alert">{t(children)}</p> : null
}
