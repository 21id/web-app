import { useState } from 'react'
import type { KeyboardEvent, PointerEvent } from 'react'
import { BarChart3 } from 'lucide-react'
import { formatDate } from '../dates'
import { useLocale, useT } from '../i18n'
import { Loaded, useResource } from '../pages/admin/shared'
import { Empty, Panel } from './ui'
import './app-statistics.css'

const periods = [7, 30, 90] as const
type Period = typeof periods[number]
/** `null`: fewer than 3 students (`value`), or no earlier period to compare with (`previous`). */
type Figure = { value: number | null; previous: number | null }
export type Statistics = {
  days: Period
  since: string | null
  visits: Figure
  students: Figure
  new_students: Figure
  /** `null` for managers, as is `completed_only` true: they see no day before it is over. */
  team_visits: number | null
  completed_only: boolean
  /** Both `null`: a day with fewer than 3 students, hidden from managers. */
  series: { day: string; visits: number | null; students: number | null }[]
  hours: number[] | null
}

/** Visits of one app, for its developer and for administrators: the server decides what each sees. */
export function AppStatistics({ path, account }: { path: string; account: string }) {
  const t = useT()
  const [days, setDays] = useState<Period>(30)
  const resource = useResource<Statistics>(`${path}?days=${days}`, account)
  return <div className="app-statistics">
    <div className="section-tabs" role="group" aria-label={t('Period')}>
      {periods.map(value => <button key={value} type="button" aria-pressed={value === days} onClick={() => setDays(value)}>{t('{count} days', { count: value })}</button>)}
    </div>
    <Loaded resource={resource}>{data => <Report data={data} />}</Loaded>
  </div>
}

function Report({ data }: { data: Statistics }) {
  const t = useT()
  const { locale } = useLocale()
  // A calendar day of the campus: read and written as UTC so that no time zone moves it.
  const date = (day: string, options: Intl.DateTimeFormatOptions = { day: 'numeric', month: 'short' }) =>
    formatDate(day + 'T00:00:00Z', locale, locale === 'en' || locale === 'ru' ? { ...options, timeZone: 'UTC' } : { day: '2-digit', month: '2-digit', timeZone: 'UTC' })
  const students = (count: number | null) => count === null ? t('fewer than 3') : String(count)
  const counted = data.since ? t('Counting started on the day statistics were released, {date}.', { date: date(data.since, { dateStyle: 'medium' }) })
    : t('Counting started on the day statistics were released.')
  if (!data.visits.value && !data.visits.previous && !data.team_visits && data.series.every(day => day.students === 0)) {
    return <Panel><Empty icon={BarChart3} title={t('No visits in this period.')}>{counted}</Empty></Panel>
  }
  const figures: [string, Figure][] = [['Visits', data.visits], ['Unique students', data.students], ['New students', data.new_students]]
  return <>
    <dl className="stat-figures">
      {figures.map(([title, { value, previous }]) => <div key={title}>
        <dt>{t(title)}</dt>
        <dd className={value === null ? 'stat-few' : undefined}>{students(value)}</dd>
        <dd className="stat-change">{value === null || previous === null ? t('No comparison')
          : t('{delta} from the previous period', { delta: value > previous ? `+${value - previous}` : value < previous ? `−${previous - value}` : '±0' })}</dd>
      </div>)}
    </dl>
    <Panel title={t('By day')}>
      <Chart label={t('Visits and unique students by day')} columns={data.series.map(row => ({
        key: row.day, visits: row.visits ?? 0, students: row.students,
        text: `${date(row.day)}: ${t('Visits')} ${row.visits ?? '—'}, ${t('Unique students')} ${students(row.students)}`,
      }))} ticks={[date(data.series[0].day), date(data.series[data.series.length - 1].day)]} />
      <ul className="stat-legend" aria-hidden><li className="stat-visits">{t('Visits')}</li><li className="stat-students">{t('Unique students')}</li></ul>
      <Table summary={t('Show as a table')} head={[t('Day'), t('Visits'), t('Unique students')]}
        rows={[...data.series].reverse().map(row => [date(row.day), row.visits ?? '—', students(row.students)])} />
    </Panel>
    <Panel title={t('By hour of day')}>
      {data.hours ? <>
        <Chart label={t('Visits by hour of day')} columns={data.hours.map((visits, hour) => ({
          key: String(hour), visits, text: `${clock(hour)}: ${t('Visits')} ${visits}`,
        }))} ticks={['00:00', '06:00', '12:00', '18:00', '23:00']} />
        <Table summary={t('Show as a table')} head={[t('Hour'), t('Visits')]} rows={data.hours.map((visits, hour) => [clock(hour), visits])} />
      </> : <p className="muted">{t('Shown once at least 3 students have visited on one day of this period, so that nobody can be followed by the hour.')}</p>}
    </Panel>
    <ul className="stat-notes muted">
      {data.completed_only && <li>{t('Completed days only: today appears tomorrow. Days with fewer than 3 students are left out of the totals and the hours.')}</li>}
      {!!data.team_visits && <li>{t('Visits by the owner and managers, not counted above: {count}', { count: data.team_visits })}</li>}
      <li>{t('A visit is a signed-in student active in the app; a new one starts after 30 minutes without activity. Days and hours are Tashkent time.')}</li>
      <li>{t('A new student had no visit in the 35 days before.')} {data.days > 35 && t('Over 90 days, a student who returns after more than 35 days is counted again.')}</li>
      <li>{counted}</li>
    </ul>
  </>
}

const clock = (hour: number) => `${String(hour).padStart(2, '0')}:00`

type Column = { key: string; visits: number; students?: number | null; text: string }

/** Bars in percentages, so the drawing follows any width. One stop for the keyboard; arrows move. */
function Chart({ label, columns, ticks }: { label: string; columns: Column[]; ticks: string[] }) {
  const [chosen, setChosen] = useState<number>()
  const last = columns.length - 1
  const active = chosen === undefined || chosen > last ? undefined : chosen
  const top = Math.max(1, ...columns.map(column => column.visits))
  const width = 100 / columns.length
  const point = (event: PointerEvent<SVGSVGElement>) => {
    const box = event.currentTarget.getBoundingClientRect()
    if (box.width) setChosen(Math.min(last, Math.max(0, Math.floor((event.clientX - box.left) / box.width * columns.length))))
  }
  const move = (event: KeyboardEvent) => {
    const from = active ?? last
    const to = { ArrowLeft: from - 1, ArrowRight: from + 1, Home: 0, End: last }[event.key]
    if (to === undefined) return
    event.preventDefault()
    setChosen(Math.min(last, Math.max(0, to)))
  }
  const bar = (index: number, value: number, share: number) => ({
    x: `${(index + (1 - share) / 2) * width}%`, width: `${width * share}%`, y: `${100 - value / top * 100}%`, height: `${value / top * 100}%`, rx: 2,
  })
  return <figure className="stat-chart">
    <p className="stat-readout" aria-live="polite">{active === undefined ? label : columns[active].text}</p>
    <span className="stat-top" aria-hidden>{top}</span>
    <div className="stat-plot" tabIndex={0} role="group" aria-label={label} onKeyDown={move} onFocus={() => setChosen(value => value ?? last)} onBlur={() => setChosen(undefined)}>
      <svg width="100%" height="100%" aria-hidden onPointerMove={point} onPointerDown={point} onPointerLeave={event => { if (event.pointerType === 'mouse') setChosen(undefined) }}>
        {active !== undefined && <rect className="stat-cursor" x={`${active * width}%`} width={`${width}%`} y="0" height="100%" />}
        {columns.map((column, index) => <g key={column.key}>
          <rect className="stat-bar" {...bar(index, column.visits, .8)} />
          {!!column.students && <rect className="stat-bar-students" {...bar(index, column.students, .44)} />}
        </g>)}
      </svg>
    </div>
    <div className="stat-ticks" aria-hidden>{ticks.map(tick => <span key={tick}>{tick}</span>)}</div>
  </figure>
}

function Table({ summary, head, rows }: { summary: string; head: string[]; rows: (string | number)[][] }) {
  return <details className="stat-table">
    <summary>{summary}</summary>
    <table>
      <thead><tr>{head.map(title => <th key={title} scope="col">{title}</th>)}</tr></thead>
      <tbody>{rows.map(([first, ...rest]) => <tr key={first}><th scope="row">{first}</th>{rest.map((value, index) => <td key={index}>{value}</td>)}</tr>)}</tbody>
    </table>
  </details>
}
