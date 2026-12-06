import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import type { Measure } from '../api'
import { Bars, Line, Pairs } from './charts'

afterEach(cleanup)

const measure = (values: Measure['values'], name = 'flights', percent = false): Measure => ({ name, percent, values })

describe('Bars', () => {
  it('draws one row per category with its formatted value', () => {
    render(<Bars categories={['Delta', 'United']} measure={measure([1200, 800])} />)
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe('flights for 2 rows')
    expect(screen.getByText('Delta')).toBeTruthy()
    expect(screen.getByText('1,200')).toBeTruthy()
    expect(screen.getByText('800')).toBeTruthy()
  })

  it('scales to the largest value and starts at zero', () => {
    const { container } = render(<Bars categories={['a', 'b']} measure={measure([100, 25])} />)
    const widths = [...container.querySelectorAll<HTMLElement>('.bar')].map((bar) => bar.style.width)
    expect(widths).toEqual(['100%', '25%'])
  })

  it('draws a negative value to the left of the zero line', () => {
    const { container } = render(<Bars categories={['early', 'late']} measure={measure([-10, 30], 'delay')} />)
    const bars = [...container.querySelectorAll<HTMLElement>('.bar')]
    expect(bars[0].className).toContain('negative')
    expect(bars[1].className).not.toContain('negative')
    expect(parseFloat(bars[0].style.left) + parseFloat(bars[0].style.width)).toBeCloseTo(25)
  })

  it('shows percentages and missing values without failing', () => {
    render(<Bars categories={['a', 'b']} measure={measure([77.5, null], 'on_time_rate', true)} />)
    expect(screen.getByText('77.5%')).toBeTruthy()
    expect(screen.getByText('null')).toBeTruthy()
  })

  it('does not divide by zero when every value is zero', () => {
    const { container } = render(<Bars categories={['a']} measure={measure([0])} />)
    expect(container.querySelector<HTMLElement>('.bar')?.style.width).toBe('0%')
  })
})

describe('Pairs', () => {
  it('names the series and gives each part a bar for each of them', () => {
    const { container } = render(
      <Pairs
        categories={['late aircraft', 'weather']}
        series={[
          { name: '2008', values: [22.95, 30] },
          { name: '2025', values: [50.31, 10] },
        ]}
      />,
    )
    expect(screen.getByRole('img').getAttribute('aria-label')).toContain('2008 and 2025')
    expect(container.querySelectorAll('.acc-row')).toHaveLength(4)
    expect(screen.getByText('50.31%')).toBeTruthy()
  })
})

describe('Line', () => {
  const points = ['2024-01', '2024-02', '2024-03', '2024-04']

  it('reads out the last point until the pointer moves', () => {
    const { container } = render(<Line categories={points} measure={measure([10, 20, 15, 30], 'delay_minutes')} />)
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe('delay minutes over 4 points')
    expect(container.querySelector('.readout')?.textContent).toBe('2024-04: 30')
  })

  it('reads out the nearest point under the pointer', () => {
    const { container } = render(<Line categories={points} measure={measure([10, 20, 15, 30])} />)
    const svg = container.querySelector('svg')!
    svg.getBoundingClientRect = () => ({ left: 0, width: 960, top: 0, height: 260, right: 960, bottom: 260, x: 0, y: 0, toJSON: () => ({}) })
    fireEvent.mouseMove(svg, { clientX: 64 })
    expect(container.querySelector('.readout')?.textContent).toBe('2024-01: 10')
    fireEvent.mouseLeave(svg)
    expect(container.querySelector('.readout')?.textContent).toBe('2024-04: 30')
  })

  it('draws a flat series without failing', () => {
    const { container } = render(<Line categories={points} measure={measure([5, 5, 5, 5])} />)
    expect(container.querySelector('polyline')?.getAttribute('points')).not.toContain('NaN')
  })
})
