import { useState } from 'react'

import type { Answer, Cell, Measure, Setup } from '../api'
import { formatCell, label } from '../format'
import { Bars, Line, Pairs } from './charts'
import { Disclosure, Sql, Tile } from './common'

const STATUS = {
  ok: ['good', '✓ Ran'],
  bad_sql: ['bad', '✕ Query failed'],
  malformed: ['bad', '✕ Unusable reply'],
  refused: ['warn', '! Refused'],
} as const

const TABLE_ROWS = 200

/** The result as CSV: quoted where needed, a missing value left empty. */
export function toCsv(columns: string[], rows: Cell[][]): string {
  const field = (value: Cell) => {
    const text = value === null ? '' : String(value)
    return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  return [columns, ...rows].map((row) => row.map(field).join(',')).join('\n')
}

function CopyCsv({ answer }: { answer: Answer }) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      className="small"
      title="Copy every row of the result as CSV"
      onClick={() => {
        navigator.clipboard.writeText(toCsv(answer.columns, answer.rows)).then(() => {
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        })
      }}
    >
      {copied ? 'Copied' : 'Copy as CSV'}
    </button>
  )
}

function Table({ answer }: { answer: Answer }) {
  const numeric = answer.columns.map((_, i) => answer.rows.every((r) => r[i] === null || typeof r[i] === 'number'))
  return (
    <div className="table-scroll">
      {answer.rows.length > TABLE_ROWS && (
        <div className="muted small">
          Showing the first {TABLE_ROWS} of {answer.rows.length.toLocaleString('en-US')} rows; “Copy as CSV” copies them all.
        </div>
      )}
      <table>
        <thead>
          <tr>
            {answer.columns.map((column, i) => (
              <th key={i} className={numeric[i] ? 'num' : ''}>
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {answer.rows.slice(0, TABLE_ROWS).map((row, r) => (
            <tr key={r}>
              {row.map((value, i) => (
                <td key={i} className={`${numeric[i] ? 'num' : ''} ${value === null ? 'muted' : ''}`}>
                  {formatCell(value, answer.columns[i])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** The bars from the largest value down; the query's order otherwise. */
function largestFirst(categories: string[], measure: Measure): [string[], Measure] {
  const size = (v: Cell) => (typeof v === 'number' ? v : -Infinity)
  const order = categories.map((_, i) => i).sort((a, b) => size(measure.values[b]) - size(measure.values[a]))
  return [order.map((i) => categories[i]), { ...measure, values: order.map((i) => measure.values[i]) }]
}

export function Result({ answer }: { answer: Answer }) {
  const [asTable, setAsTable] = useState(false)
  const [measure, setMeasure] = useState(0)
  const [sorted, setSorted] = useState(false)
  const chart = answer.chart
  if (answer.rows.length === 0) return <div className="muted">The query returned no rows.</div>
  if (!chart)
    return (
      <div>
        <div className="result-head">
          <span className="muted">
            {answer.rows.length.toLocaleString('en-US')} {answer.rows.length === 1 ? 'row' : 'rows'}
          </span>
          <CopyCsv answer={answer} />
        </div>
        <Table answer={answer} />
      </div>
    )
  if (chart.kind === 'tiles')
    return (
      <div className="tiles">
        {chart.tiles.map((tile) => (
          <Tile key={tile.label} label={label(tile.label)} value={formatCell(tile.value, tile.label, tile.percent)} />
        ))}
        {answer.columns.length > chart.tiles.length && <Table answer={answer} />}
      </div>
    )
  const views = (
    <div className="segmented" role="group" aria-label="View">
      <button aria-pressed={!asTable} onClick={() => setAsTable(false)}>
        Chart
      </button>
      <button aria-pressed={asTable} onClick={() => setAsTable(true)}>
        Table
      </button>
    </div>
  )
  if (chart.kind === 'parts')
    return (
      <div>
        <div className="result-head">
          <span className="muted">Share by part</span>
          <CopyCsv answer={answer} />
          {views}
        </div>
        {asTable ? <Table answer={answer} /> : <Pairs categories={chart.categories} series={chart.series} />}
      </div>
    )
  const chosen = chart.measures[measure] ?? chart.measures[0]
  const canSort = chart.kind === 'bar' && chart.categories.length > 2
  const [categories, drawn] = canSort && sorted ? largestFirst(chart.categories, chosen) : [chart.categories, chosen]
  const Drawing = chart.kind === 'line' ? Line : Bars
  return (
    <div>
      <div className="result-head">
        <span className="muted">
          {label(chosen.name)} by {label(chart.label)}
          {chart.clipped && ` · first ${chart.categories.length} rows drawn`}
        </span>
        {chart.measures.length > 1 && !asTable && (
          <select aria-label="Measure" value={measure} onChange={(e) => setMeasure(Number(e.target.value))}>
            {chart.measures.map((m, i) => (
              <option key={m.name} value={i}>
                {label(m.name)}
              </option>
            ))}
          </select>
        )}
        {canSort && !asTable && (
          <button className="small" aria-pressed={sorted} onClick={() => setSorted(!sorted)}>
            Largest first
          </button>
        )}
        <CopyCsv answer={answer} />
        {views}
      </div>
      {asTable ? <Table answer={answer} /> : <Drawing categories={categories} measure={drawn} />}
    </div>
  )
}

export function Meaning({ answer }: { answer: Answer }) {
  return (
    <Disclosure
      title="Meaning given to the model"
      summary={answer.entries.length ? `${answer.entries.length} layer entries` : 'no layer entries'}
    >
      {answer.entries.length === 0 && (
        <p className="muted">This setup sends no layer entries. About {answer.context_tokens} tokens of context.</p>
      )}
      <ul className="entries">
        {answer.entries.map((entry) => (
          <li key={entry.name}>
            <span className="badge">{entry.kind}</span> <strong>{label(entry.name)}</strong>
            <div>{entry.description}</div>
            {entry.sql && <code>{entry.sql}</code>}
          </li>
        ))}
      </ul>
    </Disclosure>
  )
}

/** What the question asks for that the data does not fully hold. */
export function Gaps({ answer }: { answer: Answer }) {
  return (
    <>
      {answer.notes?.map((note) => (
        <div key={note} className="notice warn">
          {note}
        </div>
      ))}
    </>
  )
}

export function Spent({ answer }: { answer: Answer }) {
  return (
    <>
      {answer.input_tokens.toLocaleString()} tokens in, {answer.output_tokens.toLocaleString()} out ·{' '}
      {answer.cached ? 'replayed from the cache, no cost' : `$${answer.cost_usd.toFixed(4)}`} ·{' '}
      {answer.total_seconds.toFixed(2)} s
    </>
  )
}

export default function AnswerCard({ answer, setup }: { answer: Answer; setup?: Setup }) {
  const [tone, text] = STATUS[answer.status]
  return (
    <article className="card answer">
      <header>
        <span className="badge setup">{answer.setup}</span>
        <strong>{setup?.label ?? answer.setup}</strong>
        <span className={`badge ${tone}`}>{text}</span>
        {answer.attempts > 1 && <span className="badge warn">after {answer.attempts} drafts</span>}
        <span className="muted small">{answer.model}</span>
      </header>
      {answer.reading && (
        <p className="reading">
          <span className="muted">How the model read it</span>
          {answer.reading}
        </p>
      )}
      {answer.status === 'ok' && <Result answer={answer} />}
      <Gaps answer={answer} />
      {answer.status === 'ok' && answer.truncated && <div className="badge warn">Truncated at the row limit</div>}
      {answer.status === 'refused' && <div className="notice warn">{answer.refusal}</div>}
      {answer.error && <div className="notice bad">{answer.error}</div>}
      {answer.sql && (
        <Disclosure title="SQL">
          <Sql sql={answer.sql} />
        </Disclosure>
      )}
      <Meaning answer={answer} />
      <footer className="muted small">
        <Spent answer={answer} />
      </footer>
    </article>
  )
}
