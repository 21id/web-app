// @vitest-environment jsdom
import { act } from 'react'
import { describe, expect, it } from 'vitest'
import { click, page, routes, sent, setup, show } from '../../test/harness'
import { AppStatistics } from './app-statistics'

setup()

const figure = (value: number | null, previous: number | null = null) => ({ value, previous })
const quiet = {
  days: 30, since: '2027-01-01', visits: figure(4, 6), students: figure(null), new_students: figure(5, 2), team_visits: null, completed_only: true,
  series: [{ day: '2027-01-01', visits: 3, students: 3 }, { day: '2027-01-02', visits: null, students: null }], hours: null,
}
const open = async (data: object) => {
  routes['GET /apps/a1/statistics'] = data
  await show(<AppStatistics path="/apps/a1/statistics" account="me" />)
}

describe('app statistics', () => {
  it('says "fewer than 3" for a hidden number, leaves out the hours and compares the rest', async () => {
    await open(quiet)
    expect(page()).toContain('fewer than 3')
    expect(page()).toContain('−2 from the previous period')
    expect(page()).toContain('+3 from the previous period')
    expect(page()).toContain('Shown once at least 3 students have visited')
    expect(document.querySelectorAll('.stat-chart')).toHaveLength(1)
    expect([...document.querySelectorAll('.stat-table tbody tr')].map(row => row.textContent)).toEqual(['2 Jan—fewer than 3', '1 Jan33'])
  })

  it('reads a day of the graph with the arrow keys', async () => {
    await open({ ...quiet, hours: Array.from({ length: 24 }, (_, hour) => hour === 10 ? 4 : 0) })
    const plot = document.querySelector<HTMLElement>('.stat-plot')!
    const readout = () => document.querySelector('.stat-readout')!.textContent
    await act(async () => plot.focus())
    expect(readout()).toBe('2 Jan: Visits —, Unique students fewer than 3')
    await act(async () => { plot.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })) })
    expect(readout()).toBe('1 Jan: Visits 3, Unique students 3')
  })

  it('says when counting started while there is nothing, and asks for another period', async () => {
    await open({ ...quiet, visits: figure(0), students: figure(0), new_students: figure(0), series: [{ day: '2027-01-01', visits: 0, students: 0 }] })
    expect(page()).toContain('Counting started on the day statistics were released, 1 Jan 2027.')
    await click('7 days')
    expect(sent('GET').at(-1)!.query.get('days')).toBe('7')
  })
})
