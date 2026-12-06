import type { Cell } from './api'

// Numbers that name something are not grouped with thousands separators.
const IDENTIFIER = /(^|_)(year|quarter|month|day|flight_number|id|key)$/i

export function formatCell(value: Cell, column = '', percent = false): string {
  if (value === null) return 'null'
  if (typeof value !== 'number') return String(value)
  if (IDENTIFIER.test(column)) return String(value)
  const text = value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  return percent ? `${text}%` : text
}

export const label = (name: string) => name.replace(/_/g, ' ')
