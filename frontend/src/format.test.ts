import { describe, expect, it } from 'vitest'

import { formatCell, label } from './format'

describe('formatCell', () => {
  it('groups thousands and keeps two decimals', () => {
    expect(formatCell(1234567, 'flights')).toBe('1,234,567')
    expect(formatCell(77.123456, 'on_time_rate')).toBe('77.12')
    expect(formatCell(3, 'flights')).toBe('3')
  })

  it('does not group numbers that name something', () => {
    for (const column of ['year', 'flight_year', 'month', 'day', 'quarter', 'flight_number', 'airport_id', 'carrier_key'])
      expect(formatCell(2025, column)).toBe('2025')
  })

  it('groups a number whose column only ends like a name', () => {
    expect(formatCell(12345, 'paid')).toBe('12,345')
    expect(formatCell(12345, 'monthly_flights')).toBe('12,345')
  })

  it('adds a percent sign when told to', () => {
    expect(formatCell(77, 'rate', true)).toBe('77%')
    expect(formatCell(0.5, 'rate', true)).toBe('0.5%')
  })

  it('shows missing values and text as they are', () => {
    expect(formatCell(null, 'x')).toBe('null')
    expect(formatCell('Delta Air Lines Inc.')).toBe('Delta Air Lines Inc.')
    expect(formatCell(true)).toBe('true')
  })
})

describe('label', () => {
  it('turns underscores into spaces', () => {
    expect(label('on_time_rate')).toBe('on time rate')
    expect(label('flights')).toBe('flights')
  })
})
