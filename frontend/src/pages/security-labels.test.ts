import { describe, expect, it } from 'vitest'
import { locales } from '../i18n'
import type { Catalog } from '../i18n'
import { actionLabel, methodLabels, securityLabels, unknownAction } from './security-labels'

// Names written by auth-api (infrastructure/security_events.py) and by web21.
const stored = `
  auth.signin oauth.consent.grant oauth.consent.deny oauth.consent.revoke auth.qr.approve auth.qr.deny auth.device.confirm
  auth.passkey.register auth.passkey.use auth.passkey.revoke auth.factors.revoke auth.card.use auth.card.provision
  auth.signout auth.reauth auth.handoff auth.recovery.telegram_link auth.sessions.end_all auth.session.revoke auth.account.unlink
  face.enroll face.verify face.identify face.second_factor face.remove face.room.enable face.room.disable
  profile.contacts.update profile.block.add profile.block.remove message.send
  app.create app.secret.rotate app.key.create app.key.revoke app.action.create app.view app.change_request app.request.approve app_action.approved app_notice.approve
  chat.add_manager web_apps.remove_manager community.create community.ban community_group.update community_suggestion.approve
  card.view card.applied card.details.refreshed card.provision card.request.approve cards.configure_wave card_registry.read issuance.key.reveal
  school.read tribes.metadata students.list student.view student.sync reports.resolve audit.view
  admin.access admin.student.view admin.student.sync admin.community.ban
`.trim().split(/\s+/)
const methods = ['tg_push', 'otp_telegram', 'otp_email', 'qr', 'passkey', 'face', 'email', 'telegram', 'id_card', 'terminal']
const catalogs = import.meta.glob<{ default: Catalog }>('../locales/*.ts', { eager: true })

describe('security history labels', () => {
  it('names every stored action and method', () => {
    expect(stored.filter(action => actionLabel(action) === unknownAction)).toEqual([])
    expect(methods.filter(method => !methodLabels[method])).toEqual([])
  })

  it('translates every label', () => {
    for (const locale of locales.filter(locale => locale !== 'en')) {
      const known = new Set(Object.values(catalogs).flatMap(module => Object.keys(module.default[locale])))
      expect(securityLabels.filter(label => !known.has(label)), locale).toEqual([])
    }
  })
})
