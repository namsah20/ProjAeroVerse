import { describe, expect, it } from 'vitest'

import { formatCell, label, whenUsed, yearSpan } from './format'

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

describe('whenUsed', () => {
  const now = new Date(2026, 11, 7, 18, 30)
  it('gives the time today, the day this year, and the year before that', () => {
    expect(whenUsed(new Date(2026, 11, 7, 9, 5).toISOString(), now)).toBe('9:05 AM')
    expect(whenUsed(new Date(2026, 10, 30, 9, 5).toISOString(), now)).toBe('Nov 30')
    expect(whenUsed(new Date(2025, 11, 7, 9, 5).toISOString(), now)).toBe('Dec 7, 2025')
  })
  it('says nothing for a time it cannot read', () => {
    expect(whenUsed('not a time', now)).toBe('')
  })
})

describe('yearSpan', () => {
  it('lists short runs and joins long ones into a range', () => {
    expect(yearSpan([2008, 2024, 2025])).toBe('2008, 2024 and 2025')
    expect(yearSpan([2008, 2019, 2020, 2021, 2022, 2023, 2024, 2025])).toBe('2008 and 2019 to 2025')
    expect(yearSpan([2025])).toBe('2025')
    expect(yearSpan([])).toBe('')
  })
})
