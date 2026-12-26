import { Component } from 'react'
import type { ReactNode } from 'react'
import { useT } from '../i18n'
import { Button } from './ui'

function Crash({ retry }: { retry: () => void }) {
  const t = useT()
  return <div className="panel crash" role="alert">
    <h2>{t('This part of the page stopped working')}</h2>
    <p className="muted">{t('The rest of 21ID still works. Try again, or reload the page.')}</p>
    <div className="crash-actions"><Button variant="primary" onClick={retry}>{t('Try again')}</Button><Button onClick={() => location.reload()}>{t('Reload page')}</Button></div>
  </div>
}

/** Keeps one render error from blanking the whole app. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? <Crash retry={() => this.setState({ failed: false })} /> : this.props.children
  }
}
