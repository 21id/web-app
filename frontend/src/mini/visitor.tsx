import { useCallback } from 'react'
import { rememberPage, startSignIn } from '../signin-return'
import type { MiniApp } from './api'
import { MiniWindow } from './window'

/** An app that opens without sign-in, for somebody who is not signed in to 21ID. */
export function VisitorApp({ app }: { app: MiniApp }) {
  const close = useCallback(() => location.assign('/mini'), [])
  const enter = useCallback(() => {
    rememberPage()
    location.assign(startSignIn)
  }, [])
  return <MiniWindow app={app} close={close} enter={enter} />
}
