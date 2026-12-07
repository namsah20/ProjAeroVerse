/** Which months the data holds: a row of twelve marks for each year that has any. */
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

export function monthName(month: number): string {
  return MONTHS[month - 1] ?? String(month)
}

/** `detail` gives the text of one month's mark, when there is more to say than that it is loaded. */
export default function Coverage({
  months,
  detail,
}: {
  months: [number, number][]
  detail?: (year: number, month: number) => string
}) {
  const loaded = new Set(months.map(([year, month]) => year * 100 + month))
  const years = [...new Set(months.map(([year]) => year))].sort((a, b) => a - b)
  if (years.length === 0) return null
  const full = years.filter((year) => MONTHS.every((_, i) => loaded.has(year * 100 + i + 1)))
  const said = `Months in the data: ${years
    .map((year) => (full.includes(year) ? `all of ${year}` : `part of ${year}`))
    .join(', ')}.`
  return (
    <div className="coverage" role="img" aria-label={said}>
      {years.map((year, i) => (
        <div className="coverage-row" key={year}>
          {i > 0 && year - years[i - 1] > 1 && (
            <span className="coverage-gap" title={`${years[i - 1] + 1} to ${year - 1} are not loaded`}>
              ⋯
            </span>
          )}
          <span className="coverage-year">{year}</span>
          <span className="coverage-months">
            {MONTHS.map((name, m) => {
              const on = loaded.has(year * 100 + m + 1)
              return (
                <span
                  key={name}
                  className={on ? 'coverage-month on' : 'coverage-month'}
                  title={on ? (detail?.(year, m + 1) ?? `${name} ${year}`) : `${name} ${year}: not loaded`}
                />
              )
            })}
          </span>
        </div>
      ))}
    </div>
  )
}
