import type { Method } from './api'
import { api } from './api'

export const aiModels = ['21id-fast', '21id-smart'] as const
export type AiModelName = typeof aiModels[number]

export interface AiModel {
  /** The provider's own name of the model. */
  provider_id: string
  /** US dollars per million tokens. */
  input_usd: number
  output_usd: number
  sampling: boolean
  forced_tools: boolean
  thinking: 'off' | 'low' | 'default'
}
export interface AiTotal { month: string; spent_usd: number; requests: number; input_tokens: number; output_tokens: number }
export interface AiSettingsData {
  enabled: boolean; cap_usd: number; app_budget_usd: number; student_day: number; models: Record<AiModelName, AiModel>
  configured: boolean; usage: AiTotal
}
export interface AiAppData {
  enabled: boolean; budget_usd: number; student_day: number; models: AiModelName[]
  /** AI works at all: it is on, and the server has a key. */
  available: boolean
  /** The app asks for `ai:use`. */
  declared: boolean
  /** Values set for this app; null follows the value for all apps. */
  own: { budget_usd: number | null; student_day: number | null }
  usage: AiTotal
  days: { day: string; requests: number; input_tokens: number; output_tokens: number; cost_usd: number }[]
}

export const adminAppAi = (id: string) => `/admin/apps/${encodeURIComponent(id)}/ai`
export const ownAppAi = (id: string) => `/apps/${encodeURIComponent(id)}/ai`
export const saveAi = (path: string, body: object, account: string, method: Method = 'PUT') => api(path, method, body, account)

/** Small amounts keep the digits that matter: a single answer often costs less than a cent. */
export const usd = (value: number) => `$${value !== 0 && value < .1 ? value.toFixed(4) : value.toFixed(2)}`
