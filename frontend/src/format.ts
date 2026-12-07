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

/** When a conversation was last used: the time today, else the day, with the year if not this one. */
export function whenUsed(iso: string, now = new Date()): string {
  const then = new Date(iso)
  if (Number.isNaN(then.getTime())) return ''
  if (then.toDateString() === now.toDateString())
    return then.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
  const day: Intl.DateTimeFormatOptions = { month: 'short', day: 'numeric' }
  if (then.getFullYear() !== now.getFullYear()) day.year = 'numeric'
  return then.toLocaleDateString('en-US', day)
}

/** Years as said aloud: three or more in a row become a range ("2008 and 2019 to 2025"). */
export function yearSpan(years: number[]): string {
  const runs: number[][] = []
  for (const year of years) {
    const run = runs[runs.length - 1]
    if (run && year === run[run.length - 1] + 1) run.push(year)
    else runs.push([year])
  }
  const parts = runs.flatMap((run) => (run.length > 2 ? [`${run[0]} to ${run[run.length - 1]}`] : run.map(String)))
  return parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}` : (parts[0] ?? '')
}
