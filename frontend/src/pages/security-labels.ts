/** Plain labels for the action and method names stored in `security_events` by web and auth-api. */
const actions: Record<string, string> = {
  'auth.signin': 'Sign-in',
  'auth.signout': 'Signed out',
  'auth.reauth': 'Identity confirmed',
  'auth.handoff': 'Sign-in passed to an app',
  'auth.qr.approve': 'QR sign-in approved',
  'auth.qr.deny': 'QR sign-in declined',
  'auth.device.confirm': 'Device code confirmed',
  'auth.passkey.register': 'Passkey added',
  'auth.passkey.use': 'Passkey sign-in',
  'auth.passkey.revoke': 'Passkey removed',
  'auth.factors.revoke': 'Passkeys and cards removed',
  'auth.card.use': 'Student card sign-in',
  'auth.card.provision': 'Physical card set up',
  'auth.recovery.telegram_link': 'Telegram linking started',
  'auth.sessions.end_all': 'All sessions ended',
  'auth.session.revoke': 'Device signed out',
  'auth.account.unlink': 'Account removed from a device',
  'oauth.consent.grant': 'App access allowed',
  'oauth.consent.deny': 'App access declined',
  'oauth.consent.revoke': 'App access removed',
  'face.enroll': 'Face ID added',
  'face.verify': 'Face ID check',
  'face.identify': 'Face ID check',
  'face.second_factor': 'Face ID check',
  'face.remove': 'Face ID removed',
  'face.room.enable': 'Face ID for rooms turned on',
  'face.room.disable': 'Face ID for rooms turned off',
  'profile.contacts.update': 'Contacts changed',
  'profile.block.add': 'Added to your blocked list',
  'profile.block.remove': 'Removed from your blocked list',
  'message.send': 'Message sent',
  'admin.access': 'Admin area access',
  'admin.student.view': 'An admin viewed your record',
  'admin.card.view': 'An admin viewed your record',
}

// Longest prefixes first: these cover the names built from an admin or community decision.
const families: [string, string][] = [
  ['admin.student.', 'An admin updated your record'],
  ['admin.', 'Admin action'],
  ['student.', 'Admin action'],
  ['students.', 'Admin action'],
  ['reports.', 'Admin action'],
  ['audit.', 'Admin action'],
  ['community', 'Community activity'],
  ['chat.', 'Community activity'],
  ['card', 'Student card activity'],
  ['issuance.', 'Student card activity'],
  ['app', 'App activity'],
  ['web_apps.', 'App activity'],
  ['school.', 'School data viewed'],
  ['tribes.', 'Tribe settings changed'],
]

export const unknownAction = 'Other activity'

export function actionLabel(action: string): string {
  if (Object.hasOwn(actions, action)) return actions[action]
  return families.find(([prefix]) => action.startsWith(prefix))?.[1] ?? unknownAction
}

export const methodLabels: Record<string, string> = {
  tg_push: 'Telegram confirmation',
  otp_telegram: 'Code in Telegram',
  otp_email: 'Code by email',
  telegram: 'Telegram',
  email: 'School email',
  qr: 'QR code',
  terminal: 'Terminal',
  passkey: 'Passkey',
  face: 'Face ID',
  card: 'Student card',
  id_card: 'Student card',
}

export const securityLabels = [unknownAction, ...Object.values(actions), ...families.map(([, label]) => label), ...Object.values(methodLabels)]

// First match wins: most browsers also name Chrome and Safari in their user agent.
const browsers = [[/Edg(e|A|iOS)?\//, 'Edge'], [/OPR\//, 'Opera'], [/Firefox|FxiOS/, 'Firefox'], [/Chrome|CriOS/, 'Chrome'], [/Safari/, 'Safari']] as const
const systems = [[/iPhone/, 'iPhone'], [/iPad/, 'iPad'], [/Android/, 'Android'], [/Windows/, 'Windows'], [/Mac OS X/, 'macOS'], [/Linux/, 'Linux']] as const

/** "Safari · iPhone" instead of the raw user agent; anything unrecognised is shown as sent. */
export function deviceName(userAgent: string) {
  const known = [browsers, systems].map(list => list.find(([pattern]) => pattern.test(userAgent))?.[1]).filter(Boolean)
  return known.join(' · ') || userAgent
}
