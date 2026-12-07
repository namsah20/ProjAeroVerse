import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import Coverage, { monthName } from './Coverage'

afterEach(cleanup)

const year = (y: number, months = 12): [number, number][] => Array.from({ length: months }, (_, i) => [y, i + 1])

describe('Coverage', () => {
  it('marks the loaded months of each year, and the years left out', () => {
    const { container } = render(<Coverage months={[...year(2008), ...year(2024), ...year(2025, 2)]} />)
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe(
      'Months in the data: all of 2008, all of 2024, part of 2025.',
    )
    expect([...container.querySelectorAll('.coverage-year')].map((y) => y.textContent)).toEqual(['2008', '2024', '2025'])
    expect(container.querySelectorAll('.coverage-month.on')).toHaveLength(26)
    expect(container.querySelector('.coverage-gap')?.getAttribute('title')).toBe('2009 to 2023 are not loaded')
    expect(screen.getByTitle('Mar 2025: not loaded')).toBeTruthy()
  })

  it('says what a month holds when told', () => {
    render(<Coverage months={[[2025, 1]]} detail={(y, m) => `${monthName(m)} ${y}: 500 flights`} />)
    expect(screen.getByTitle('Jan 2025: 500 flights')).toBeTruthy()
  })

  it('draws nothing without months', () => {
    const { container } = render(<Coverage months={[]} />)
    expect(container.innerHTML).toBe('')
  })
})
