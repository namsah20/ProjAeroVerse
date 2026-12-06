import { useState } from 'react'

import { formatCell, label } from '../format'
import type { Measure } from '../api'

const numbers = (measure: Measure) => measure.values.map((v) => (typeof v === 'number' ? v : 0))

/** Horizontal bars from a zero baseline, in the order of the query. */
export function Bars({ categories, measure }: { categories: string[]; measure: Measure }) {
  const values = numbers(measure)
  const low = Math.min(0, ...values)
  const span = Math.max(0, ...values) - low || 1
  const zero = (-low / span) * 100
  return (
    <div className="bars" role="img" aria-label={`${label(measure.name)} for ${categories.length} rows`}>
      {categories.map((category, index) => {
        const value = values[index]
        const width = (Math.abs(value) / span) * 100
        const text = formatCell(measure.values[index], measure.name, measure.percent)
        return (
          <div className="bar-row" key={index} title={`${category}: ${text}`}>
            <span className="bar-name">{category}</span>
            <span className="bar-track">
              <span
                className={value < 0 ? 'bar negative' : 'bar'}
                style={{ left: `${value < 0 ? zero - width : zero}%`, width: `${width}%` }}
              />
            </span>
            <span className="bar-value">{text}</span>
          </div>
        )
      })}
    </div>
  )
}

/** Two breakdowns of a whole, part by part, as pairs of bars on one scale. */
export function Pairs({ categories, series }: { categories: string[]; series: { name: string; values: number[] }[] }) {
  const most = Math.max(...series.flatMap((s) => s.values)) || 1
  return (
    <div role="img" aria-label={`shares of ${categories.length} parts for ${series.map((s) => s.name).join(' and ')}`}>
      <div className="legend">
        {series.map((s, i) => (
          <span key={s.name}>
            <i className={`swatch s${i + 1}`} /> {s.name}
          </span>
        ))}
      </div>
      {categories.map((category, c) => (
        <div className="group" key={category}>
          <span className="small">{category}</span>
          <div>
            {series.map((s, i) => (
              <div className="acc-row" key={s.name} title={`${category}, ${s.name}: ${formatCell(s.values[c], '', true)}`}>
                <span className="bar-track">
                  <span className={`bar s${i + 1}`} style={{ left: 0, width: `${(s.values[c] / most) * 100}%` }} />
                </span>
                <span className="bar-value">{formatCell(s.values[c], '', true)}</span>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

/** Round tick values that enclose the range. */
function ticksFor(low: number, high: number): number[] {
  const raw = (high - low) / 3
  const unit = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map((m) => m * unit).find((s) => s >= raw)!
  const first = Math.floor(low / step) * step
  const count = Math.ceil((high - first) / step - 1e-9)
  return Array.from({ length: count + 1 }, (_, i) => Number((first + i * step).toPrecision(12)))
}

const W = 960
const H = 260
const PAD = { left: 64, right: 16, top: 12, bottom: 28 }

/** One series over time, with a crosshair that reads out the nearest point. */
export function Line({ categories, measure }: { categories: string[]; measure: Measure }) {
  const [at, setAt] = useState<number | null>(null)
  const values = numbers(measure)
  const least = Math.min(...values)
  const most = Math.max(...values)
  const ticks = ticksFor(least, most > least ? most : least + (Math.abs(least) || 1))
  const low = ticks[0]
  const high = ticks[ticks.length - 1]
  const x = (i: number) => PAD.left + (i / Math.max(1, values.length - 1)) * (W - PAD.left - PAD.right)
  const y = (v: number) => PAD.top + (1 - (v - low) / (high - low)) * (H - PAD.top - PAD.bottom)
  const shown = (i: number) => formatCell(measure.values[i], measure.name, measure.percent)
  const every = Math.max(1, Math.ceil(categories.length / 8))
  const point = at ?? values.length - 1
  return (
    <div className="line-chart">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`${label(measure.name)} over ${categories.length} points`}
        onMouseLeave={() => setAt(null)}
        onMouseMove={(event) => {
          const box = event.currentTarget.getBoundingClientRect()
          const px = ((event.clientX - box.left) / box.width) * W
          const i = Math.round(((px - PAD.left) / (W - PAD.left - PAD.right)) * (values.length - 1))
          setAt(Math.min(values.length - 1, Math.max(0, i)))
        }}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line className="grid" x1={PAD.left} x2={W - PAD.right} y1={y(tick)} y2={y(tick)} />
            <text className="axis" x={PAD.left - 8} y={y(tick) + 4} textAnchor="end">
              {formatCell(tick, measure.name, measure.percent)}
            </text>
          </g>
        ))}
        {categories.map(
          (category, i) =>
            i % every === 0 && (
              <text className="axis" key={i} x={x(i)} y={H - 8} textAnchor="middle">
                {category}
              </text>
            ),
        )}
        <polyline className="series" points={values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} />
        {at !== null && <line className="crosshair" x1={x(at)} x2={x(at)} y1={PAD.top} y2={H - PAD.bottom} />}
        <circle className="marker" cx={x(point)} cy={y(values[point])} r={5} />
      </svg>
      <div className="readout">
        {categories[point]}: <strong>{shown(point)}</strong>
      </div>
    </div>
  )
}
