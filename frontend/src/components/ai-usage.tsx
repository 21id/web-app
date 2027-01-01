import { Sparkles } from 'lucide-react'
import type { AiAppData } from '../api-ai'
import { usd } from '../api-ai'
import { useT } from '../i18n'
import { Empty } from './ui'
import '../table.css'
import './ai-usage.css'

/** Limits and use of AI by one app, as its developer and administrators see them. No student is named. */
export function AiUsage({ data }: { data: AiAppData }) {
  const t = useT()
  return <>
    <dl className="facts">
      <div><dt>{t('Spent this month')}</dt><dd>{t('{spent} of {budget}', { spent: usd(data.usage.spent_usd), budget: usd(data.budget_usd) })}</dd></div>
      <div><dt>{t('Requests this month')}</dt><dd>{data.usage.requests}</dd></div>
      <div><dt>{t('Requests per student a day')}</dt><dd>{data.student_day}</dd></div>
      <div><dt>{t('Models')}</dt><dd>{data.models.join(', ') || '—'}</dd></div>
    </dl>
    {data.days.length ? <div className="table-wrap ai-days"><table className="data-table">
      <thead><tr><th>{t('Day')}</th><th>{t('Requests')}</th><th>{t('Tokens in')}</th><th>{t('Tokens out')}</th><th>{t('Cost')}</th></tr></thead>
      <tbody>{data.days.map(row => <tr key={row.day}>
        <td data-label={t('Day')}><strong>{row.day}</strong></td>
        <td data-label={t('Requests')}>{row.requests}</td>
        <td data-label={t('Tokens in')}>{row.input_tokens}</td>
        <td data-label={t('Tokens out')}>{row.output_tokens}</td>
        <td data-label={t('Cost')}>{usd(row.cost_usd)}</td>
      </tr>)}</tbody>
    </table></div> : <Empty icon={Sparkles} title={t('No AI requests in the last 30 days.')} />}
  </>
}
