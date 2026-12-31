import type { Locale } from './i18n'

export type SeriesState = 'draft' | 'open' | 'full' | 'closed'
/** What the shared link shows, also without a session. */
export interface PublicSeries {
  id: string; name: string; price_tiyin: number; pickup_campuses: string[]; details_deadline: string
  offer_url: string; offer_version: string; state: SeriesState; left: number
}
export interface CardDraft {
  name: string; surname: string; nickname: string; campus: string; student_id: string | null; photo_url: string | null
  version: string; missing: ('name' | 'photo')[]
  photo_rules: { min_width: number; min_height: number; ratio: string; max_bytes: number; formats: string[] }
}
export type StepName = 'ordered' | 'paid' | 'photo' | 'printed' | 'handed_over' | 'cancelled'
export interface TimelineStep { step: StepName; state: 'done' | 'current' | 'todo' | 'problem'; at: string | null }
export interface CardOrder {
  id: string; series_id: string; series_name: string; application_id: string; status: 'reserved' | 'paid' | 'bought' | 'printed' | 'delivered' | 'cancelled'
  payment_status: string; price_tiyin: number; pickup_campus: string; offer_url: string; offer_version: string
  checkout_url: string | null; payment_view_url: string | null; can_cancel: boolean; expires_at: string | null; needs_refund: boolean
  details_deadline: string | null; photo_status: 'pending' | 'approved' | 'rejected' | null; photo_reason: string | null; can_change_details: boolean
  card: { name: string; surname: string; nickname: string; campus: string; photo_url: string | null; document: string | null } | null
  timeline: TimelineStep[]
}

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/** The series a link names. `broken` means the link was changed or cut off, so there is nothing to ask the server. */
export function linkedSeries(search: string): { id?: string; broken?: true } {
  const values = new URLSearchParams(search).getAll('series')
  if (!values.length) return {}
  return values.length === 1 && uuid.test(values[0]) ? { id: values[0].toLowerCase() } : { broken: true }
}

/** Payment pages and receipts are opened only over HTTPS, receipts only at the provider. */
export function secureLink(value: string | null | undefined, receipt = false) {
  if (!value) return undefined
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && (!receipt || url.hostname === 'checkout.multicard.uz') ? url.href : undefined
  } catch { return undefined }
}

export function price(tiyin: number, locale: Locale) {
  return `${new Intl.NumberFormat(locale === 'en' ? 'en-GB' : 'ru', { maximumFractionDigits: 2 }).format(tiyin / 100)} UZS`
}

/** The order the student is waiting for: unpaid, being made or just handed over. */
export function currentOrder(orders: CardOrder[]) {
  return orders.find(order => order.status !== 'cancelled' && order.status !== 'delivered') ?? orders.find(order => order.status === 'delivered')
}

/** No payment was confirmed as created: neither paying again nor cancelling is safe without an administrator. */
export const unconfirmed = (order: Pick<CardOrder, 'status' | 'can_cancel'>) => order.status === 'reserved' && !order.can_cancel

export type Block = 'photo' | 'details' | 'pickup' | 'offer' | 'series'
const blocks: Record<string, Block> = {
  photo_required: 'photo', photo_too_small: 'photo', photo_wrong_shape: 'photo',
  details_changed: 'details', pickup_not_available: 'pickup', offer_changed: 'offer', series_full: 'series', series_closed: 'series', series_not_found: 'series',
}
/** The part of the order form a refusal belongs to. */
export const refusedBlock = (code = ''): Block | undefined => Object.hasOwn(blocks, code) ? blocks[code] : undefined

/** The part of the picture that will be printed, in pixels of the original file. */
export interface Crop { x: number; y: number; width: number; height: number }
export function cropArea(natural: { width: number; height: number }, ratio: number, zoom: number, horizontal: number, vertical: number): Crop {
  const width = Math.min(natural.width, natural.height * ratio) / zoom
  const height = width / ratio
  return { width, height, x: (natural.width - width) * horizontal / 100, y: (natural.height - height) * vertical / 100 }
}

/** The size of the saved picture: never enlarged, so a small photo cannot pass as a sharp one. */
export function outputSize(crop: Crop, ratio: number, limit: number) {
  const height = Math.floor(Math.min(limit, crop.height + 0.001))
  return { width: Math.round(height * ratio), height }
}

type Translate = (source: string) => string
const statusNames: Record<string, string> = {
  submitted: 'Application submitted', approved: 'Approved', rejected: 'Rejected', revoked: 'Revoked', active: 'Active',
  reserved: 'Reserved, awaiting payment', paid: 'Paid', bought: 'Card purchased', printed: 'Printed', delivered: 'Handed over', cancelled: 'Cancelled', expired: 'Expired',
}
const paymentNames: Record<string, string> = {
  pending: 'Awaiting payment', paid: 'Paid', unpaid: 'Unpaid', failed: 'Payment failed', refunded: 'Refunded', cancelled: 'Cancelled', expired: 'Expired',
  creating: 'Payment being created', unknown: 'Payment status unconfirmed', refund_due: 'Paid after cancellation, refund needed',
}
export const statusLabel = (t: Translate, value: string) => t(statusNames[value] ?? value)
/** A cancelled order keeps the last state of its payment, which would read as if it could still be paid. */
export function paymentLabel(t: Translate, { status, payment_status, needs_refund }: { status: string; payment_status: string; needs_refund?: boolean }) {
  const state = needs_refund ? 'refund_due' : status === 'cancelled' && payment_status !== 'paid' ? 'unpaid' : payment_status
  return t(paymentNames[state] ?? state)
}

// Administrator

export type OrderGroup = 'needs_refund' | 'photo_review' | 'photo_rejected' | 'unpaid' | 'to_print' | 'printed' | 'handed_over' | 'cancelled'
/** What needs a person comes first. */
export const orderGroups: readonly OrderGroup[] = ['needs_refund', 'photo_review', 'photo_rejected', 'unpaid', 'to_print', 'printed', 'handed_over', 'cancelled']
export interface AdminSeries extends PublicSeries {
  limit: number; reserved: number; paid: number; audience: 'all_verified' | 'submitted'
  link: string; announced_at: string | null; opened_at: string | null; closed_at: string | null; counts: Record<OrderGroup, number>
}
export interface AdminOrder extends CardOrder { student: { id: string; nickname: string }; revision: string; receipt_url: string | null; ready_to_print: boolean; uid: string | null }

/** The same groups as the server's `counts`. A refund is counted beside the state of the order. */
export function inGroup(order: Pick<AdminOrder, 'status' | 'photo_status' | 'needs_refund'>, group: OrderGroup) {
  if (group === 'needs_refund') return order.needs_refund
  if (order.status === 'paid' || order.status === 'bought') return group === (order.photo_status === 'pending' ? 'photo_review' : order.photo_status === 'rejected' ? 'photo_rejected' : 'to_print')
  return group === (order.status === 'reserved' ? 'unpaid' : order.status === 'delivered' ? 'handed_over' : order.status)
}

export type Fulfilment = 'bought' | 'printed' | 'delivered'
/** The next step an order can take now; `undefined` while something else has to happen first. */
export function nextStep(order: Pick<AdminOrder, 'status' | 'photo_status' | 'ready_to_print'>, deadlinePassed: boolean): Fulfilment | undefined {
  if (order.status === 'paid') return 'bought'
  if (order.status === 'bought') return order.ready_to_print && deadlinePassed && order.photo_status !== 'pending' && order.photo_status !== 'rejected' ? 'printed' : undefined
  return order.status === 'printed' ? 'delivered' : undefined
}

export function inBatches<T>(items: readonly T[], size = 100): T[][] {
  return Array.from({ length: Math.ceil(items.length / size) }, (_, index) => items.slice(index * size, (index + 1) * size))
}

export interface SeriesTerms { name: string; limit: string; price: string; pickup_campuses: string[]; deadline: string; audience: 'all_verified' | 'submitted'; offer_url: string; offer_version: string }
/** Why a series cannot be created; without a valid offer students would have nothing to accept. */
export function termsProblems(terms: SeriesTerms, now = Date.now()): { field: keyof SeriesTerms; message: string }[] {
  const deadline = new Date(terms.deadline).getTime()
  const rows: [keyof SeriesTerms, boolean, string][] = [
    ['name', !terms.name.trim(), 'Enter a name.'],
    ['limit', !/^[1-9]\d{0,6}$/.test(terms.limit), 'Enter how many cards you can make.'],
    ['price', !(Number(terms.price) > 0) || !/^\d+(?:\.\d{1,2})?$/.test(terms.price), 'Enter a price in UZS.'],
    ['pickup_campuses', !terms.pickup_campuses.length, 'Choose at least one campus.'],
    ['deadline', !(deadline > now), 'Choose a time in the future.'],
    ['offer_version', !/^[a-zA-Z0-9._-]{1,80}$/.test(terms.offer_version), 'Enter the version of the offer: letters, digits, dots or hyphens.'],
    ['offer_url', !offerValid(terms.offer_url, terms.offer_version), 'A series cannot open without a public offer. Enter its HTTPS address; the version must be a part of the path, like …/offers/v1/offer.pdf.'],
  ]
  return rows.flatMap(([field, wrong, message]) => wrong ? [{ field, message }] : [])
}

function offerValid(value: string, version: string) {
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password && !value.includes('#') && Boolean(version) && url.pathname.split('/').includes(version)
  } catch { return false }
}
