// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { calls, click, dialog, page, refusal, routes, sent, settle, setup, show, shows } from '../../../test/harness'
import type { AiAppData, AiSettingsData } from '../../api-ai'
import { usd } from '../../api-ai'
import { AiSettings, AppAi } from './ai'

setup()

const usage = { month: '2027-01', spent_usd: 0.0123, requests: 7, input_tokens: 900, output_tokens: 80 }
const model = { provider_id: 'claude-haiku-5-5', input_usd: 0.1, output_usd: 0.5, sampling: false, forced_tools: true, thinking: 'off' as const }
const settings: AiSettingsData = {
  enabled: true, cap_usd: 50, app_budget_usd: 5, student_day: 20, configured: true, usage,
  models: { '21id-fast': model, '21id-smart': { ...model, provider_id: 'claude-sonnet-5-6', input_usd: 2, output_usd: 10, forced_tools: false, thinking: 'low' } },
}
const app: AiAppData = {
  enabled: true, budget_usd: 5, student_day: 20, models: ['21id-fast'], available: true, declared: true, own: { budget_usd: null, student_day: null }, usage,
  days: [{ day: '2027-01-01', requests: 7, input_tokens: 900, output_tokens: 80, cost_usd: 0.0123 }],
}
const input = (name: string) => document.querySelector<HTMLInputElement>(`[name="${name}"]`)!
const reason = async (text: string) => {
  dialog()!.querySelector('textarea')!.value = text
  await click('Save', dialog()!)
}

describe('AI settings', () => {
  it('sends every value with a reason, and keeps the prices of both models', async () => {
    routes['GET /admin/ai'] = settings
    routes['PUT /admin/ai'] = settings
    await show(<AiSettings account="me" />)
    await shows('$0.0123 of $50.00')
    input('app_budget_usd').value = '7.5'
    input('21id-smart provider_id').value = 'claude-opus-5-6'
    input('21id-smart forced_tools').checked = true
    await click('Save')
    expect(sent('PUT')).toHaveLength(0)
    await reason('New term')
    const { '21id-fast': fast, '21id-smart': smart } = settings.models
    expect(sent('PUT')[0].body).toEqual({
      enabled: true, cap_usd: 50, app_budget_usd: 7.5, student_day: 20, reason: 'New term',
      models: { '21id-fast': fast, '21id-smart': { ...smart, provider_id: 'claude-opus-5-6', forced_tools: true } },
    })
    await shows('Saved')
  })

  it('says when the server has no key, and why a change was refused', async () => {
    routes['GET /admin/ai'] = { ...settings, configured: false }
    routes['PUT /admin/ai'] = refusal(422, 'Check the values')
    await show(<AiSettings account="me" />)
    await shows('ANTHROPIC_API_KEY')
    await click('Save')
    await reason('Trying')
    await shows('Check the values')
  })
})

describe('AI of one app', () => {
  it('shows what it used and leaves empty fields to the common values', async () => {
    routes['GET /admin/apps/a1/ai'] = app
    routes['PUT /admin/apps/a1/ai'] = app
    await show(<AppAi id="a1" account="me" name="Planner" />)
    await shows('2027-01-01')
    expect(input('budget_usd').placeholder).toBe('5')
    input('student_day').value = '3'
    input('21id-smart').checked = true
    await click('Save')
    expect(page()).toContain('Change AI for Planner?')
    await reason('A contest')
    expect(sent('PUT')[0].body).toEqual({ enabled: true, budget_usd: null, student_day: 3, models: ['21id-fast', '21id-smart'], reason: 'A contest' })
    await settle()
    expect(calls.filter(call => call.method === 'GET')).toHaveLength(2)
  })
})

it('small amounts keep their digits', () => {
  expect([0, 0.0004, 0.25, 12].map(usd)).toEqual(['$0.00', '$0.0004', '$0.25', '$12.00'])
})
