import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, type Quality as Report } from '../api'
import Quality from './Quality'

afterEach(cleanup)

const report = (changes: Partial<Report> = {}): Report => ({
  groups: [{ name: 'all', files: 2, rows_in: 30, quarantined: 1, passed: 29 }],
  errors: { 'rule:bad_date': 1 },
  warnings: {},
  contracts: [],
  months: [
    { year: 2025, month: 1, read: 20, loaded: 19, quarantined: 1, warnings: 3 },
    { year: 2025, month: 2, read: 10, loaded: 10, quarantined: 0, warnings: 0 },
  ],
  crosscheck: {
    source: 'https://example.org/aggregates',
    measures: ['Flights', 'Cancelled'],
    years: [{ year: 2025, months: 2, cells: 40, exact: [0.975, 1] }],
    cells: 40,
    exact: [0.975, 1],
  },
  ...changes,
})

describe('Quality', () => {
  it('shows each month as loaded, and the agreement with the aggregates', async () => {
    vi.spyOn(api, 'quality').mockResolvedValue(report())
    render(<Quality />)
    expect(await screen.findByTitle('Jan 2025: 19 flights loaded, 1 set aside, 3 warnings')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /By month/ }))
    expect(screen.getByText('Feb 2025')).toBeTruthy()
    expect(screen.getAllByText('97.50%')).toHaveLength(2) // the year and all years
    expect(screen.getByText('(2 months)')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'BTS delay-cause table' }).getAttribute('href')).toBe(
      'https://example.org/aggregates',
    )
  })

  it('leaves out the agreement when the cross-check was not run', async () => {
    vi.spyOn(api, 'quality').mockResolvedValue(report({ crosscheck: null }))
    render(<Quality />)
    await screen.findByText('Months in the data')
    expect(screen.queryByText('Agreement with the published aggregates')).toBeNull()
  })
})
