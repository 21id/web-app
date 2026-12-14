import { useEffect, useId, useRef } from 'react'
import type { ButtonHTMLAttributes, ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { ArrowUpRight, UserRound, X } from 'lucide-react'

export function Brand() {
  return <span className="brand"><img src="/21.svg" alt="21ID" /></span>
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

export function Heading({ title, subtitle, action }: { title: string; subtitle?: string; action?: ReactNode }) {
  return <header className="page-heading"><div><h1>{title}</h1>{subtitle && <p>{subtitle}</p>}</div>{action}</header>
}

export function Panel({ title, action, children, className = '' }: { title?: string; action?: ReactNode; children: ReactNode; className?: string }) {
  return <section className={`panel ${className}`}>{(title || action) && <div className="panel-heading">{title && <h2>{title}</h2>}{action}</div>}{children}</section>
}

export function Empty({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children?: ReactNode }) {
  return <div className="empty"><div className="tile-icon"><Icon size={21} aria-hidden /></div><strong>{title}</strong>{children && <p>{children}</p>}</div>
}

export function Row({ icon: Icon, title, detail, children }: { icon: LucideIcon; title: string; detail?: string; children?: ReactNode }) {
  return <li className="list-row"><div className="tile-icon"><Icon size={19} aria-hidden /></div><div className="row-copy"><strong>{title}</strong>{detail && <span>{detail}</span>}</div>{children && <div className="row-actions">{children}</div>}</li>
}

export function Dialog({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const dialog = ref.current
    if (dialog) dialog.showModal()
    return () => { dialog?.close() }
  }, [])
  return <dialog className="dialog" ref={ref} aria-labelledby={titleId} onCancel={event => { event.preventDefault(); close() }}>
    <header><h2 id={titleId}>{title}</h2><button className="icon-button" aria-label="Close" onClick={close}><X size={21} /></button></header>
    {children}
  </dialog>
}

export function ErrorMessage({ children }: { children: string }) {
  return children ? <p className="notice" role="alert">{children}</p> : null
}
