import { useState } from 'react'

import { api, type Evaluation as Report, type QuestionRow, type Setup } from '../api'
import { Loading, Sql, Tile } from '../components/common'
import { label } from '../format'
import { useAsync } from '../useAsync'

const percent = (share: number) => (share * 100).toFixed(1)

// Column order of the report, which is not alphabetical.
const ORDER: Record<string, string[]> = {
  category: ['simple', 'ranking', 'ambiguity', 'ambiguous_metric', 'time', 'code_reuse', 'geography', 'unanswerable'],
  ambiguity: ['none', 'metric', 'time', 'entity', 'geography'],
}

/** Accuracy per setup, one bar per model, with the bootstrap interval as a line. */
function Accuracy({ report, setups }: { report: Report; setups: Setup[] }) {
  const ids = [...new Set(report.accuracy.map((r) => String(r.setup)))]
  return (
    <div>
      <div className="legend">
        {report.models.map((m, i) => (
          <span key={m}>
            <i className={`swatch s${i + 1}`} /> {m}
          </span>
        ))}
        <span className="muted">line: 95% interval</span>
      </div>
      {ids.map((id) => (
        <div className="group" key={id}>
          <span className="bar-name">
            <strong>{id}</strong> {setups.find((s) => s.id === id)?.label}
          </span>
          <div>
            {report.models.map((m, i) => {
              const row = report.accuracy.find((r) => r.setup === id && r.model === m)
              if (!row) return null
              const [value, low, high] = [row.execution_accuracy, row.ci_low, row.ci_high].map(Number)
              return (
                <div className="acc-row" key={m} title={`${m}, setup ${id}: ${percent(value)}% (${percent(low)} to ${percent(high)})`}>
                  <span className="bar-track">
                    <span className={`bar s${i + 1}`} style={{ left: 0, width: `${value * 100}%` }} />
                    <span className="whisker" style={{ left: `${low * 100}%`, width: `${(high - low) * 100}%` }} />
                  </span>
                  <span className="bar-value">{percent(value)}%</span>
                </div>
              )
            })}
          </div>
        </div>
      ))}
    </div>
  )
}

/** Setups by question group, shaded by accuracy; the number is always written. */
function Heat({ rows, by, model }: { rows: Report['categories']; by: 'category' | 'ambiguity'; model: string }) {
  const mine = rows.filter((r) => r.model === model)
  const columns = (ORDER[by] ?? []).filter((c) => mine.some((r) => r[by] === c))
  const setups = [...new Set(mine.map((r) => String(r.setup)))]
  return (
    <div className="table-scroll">
      <table className="heat">
        <thead>
          <tr>
            <th>Setup</th>
            {columns.map((c) => (
              <th key={c} className="num">
                {label(c)} (n={Number(mine.find((r) => r[by] === c)?.questions)})
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {setups.map((s) => (
            <tr key={s}>
              <td>{s}</td>
              {columns.map((c) => {
                const found = mine.find((r) => r.setup === s && r[by] === c)
                const value = found ? Number(found.execution_accuracy) : null
                return (
                  <td
                    key={c}
                    className="num"
                    style={value === null ? undefined : { background: `color-mix(in srgb, var(--series-1) ${Math.round(value * 45)}%, transparent)` }}
                  >
                    {value === null ? '–' : percent(value)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Detail({ id, model }: { id: string; model: string }) {
  const detail = useAsync(() => api.question(id, model), `${id} ${model}`)
  if (!detail.data || detail.data.id !== id || detail.data.model !== model)
    return <Loading error={detail.error} retry={detail.reload} />
  // One block per setup; repeats that wrote the same query are shown once.
  const blocks = new Map<string, { setup: string; repeats: number[]; right: boolean; sql: string; error: string }>()
  for (const a of detail.data.answers) {
    const key = `${a.setup}|${a.sql}|${a.execution_match}`
    const block = blocks.get(key) ?? { setup: a.setup, repeats: [], right: a.execution_match, sql: a.sql, error: a.error }
    block.repeats.push(a.repeat)
    blocks.set(key, block)
  }
  return (
    <div className="detail">
      <h3>Reference query</h3>
      <Sql sql={detail.data.reference_sql} />
      {[...blocks.values()].map((b) => (
        <div key={`${b.setup}${b.repeats}`}>
          <h3>
            Setup {b.setup} <span className={`badge ${b.right ? 'good' : 'bad'}`}>{b.right ? '✓ right' : '✕ wrong'}</span>{' '}
            <span className="muted small">repeat {b.repeats.join(', ')}</span>
          </h3>
          {b.sql ? <Sql sql={b.sql} /> : <div className="notice bad">{b.error}</div>}
        </div>
      ))}
    </div>
  )
}

function Questions({ model }: { model: string }) {
  const questions = useAsync(api.questions, 'questions')
  const [category, setCategory] = useState('all')
  const [missed, setMissed] = useState(true)
  const [search, setSearch] = useState('')
  const [open, setOpen] = useState('')
  if (!questions.data) return <Loading error={questions.error} retry={questions.reload} />
  const scores = (q: QuestionRow) => Object.entries(q.scores[model] ?? {})
  const categories = ['all', ...new Set(questions.data.map((q) => q.category))]
  const shown = questions.data.filter(
    (q) =>
      (category === 'all' || q.category === category) &&
      (!missed || scores(q).some(([, s]) => s < 1)) &&
      `${q.id} ${q.question}`.toLowerCase().includes(search.toLowerCase()),
  )
  return (
    <section className="card">
      <h2>Question by question</h2>
      <div className="toolbar">
        <select aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
          {categories.map((c) => (
            <option key={c} value={c}>
              {label(c)}
            </option>
          ))}
        </select>
        <label>
          <input type="checkbox" checked={missed} onChange={(e) => setMissed(e.target.checked)} /> Only questions some setup missed
        </label>
        <input type="search" aria-label="Search questions" placeholder="Search…" value={search} onChange={(e) => setSearch(e.target.value)} />
        <span className="muted">{shown.length} shown</span>
      </div>
      <ul className="question-list">
        {shown.map((q) => (
          <li key={q.id}>
            <button aria-expanded={open === q.id} onClick={() => setOpen(open === q.id ? '' : q.id)}>
              <span className="muted">{q.id}</span>
              <span className="grow">{q.question}</span>
              <span className="marks">
                {scores(q).map(([setup, share]) => (
                  <span key={setup} className={`badge ${share === 1 ? 'good' : share === 0 ? 'bad' : 'warn'}`} title={`${setup}: right in ${Math.round(share * 100)}% of repeats`}>
                    {share === 1 ? '✓' : share === 0 ? '✕' : '~'} {setup}
                  </span>
                ))}
              </span>
            </button>
            {open === q.id && <Detail id={q.id} model={model} />}
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function Evaluation({ setups }: { setups: Setup[] }) {
  const evaluation = useAsync(api.evaluation, 'evaluation')
  const [chosen, setChosen] = useState('')
  if (!evaluation.data) return <Loading error={evaluation.error} retry={evaluation.reload} />
  const report = evaluation.data
  const model = chosen || report.models[0]
  const comparisons = report.comparisons.filter((r) => r.model === model)
  const failures = report.failures.filter((r) => r.model === model)
  const failureColumns = Object.keys(failures[0] ?? {}).filter((c) => c !== 'model' && c !== 'setup')
  const signed = (v: number) => `${v >= 0 ? '+' : ''}${percent(v)}`
  const p = (v: number) => (v < 0.001 ? '<0.001' : v.toFixed(3))

  return (
    <main className="page">
      <h1>Evaluation</h1>
      <p className="muted">
        The published run on frozen test questions. These pages only read what the report wrote.
      </p>
      <div className="tiles">
        <Tile label="Run and code commit" value={`${report.run} · ${report.commit}`} />
        <Tile label="Test questions" value={String(report.questions)} />
        <Tile label="Repeats" value={String(report.repeats)} />
        <Tile label="Answers scored" value={report.answers.toLocaleString('en-US')} />
      </div>
      <section className="card">
        <h2>Execution accuracy</h2>
        <Accuracy report={report} setups={setups} />
      </section>
      <div className="toolbar">
        <span className="muted">Tables below show</span>
        <div className="segmented" role="group" aria-label="Model">
          {report.models.map((m) => (
            <button key={m} aria-pressed={m === model} onClick={() => setChosen(m)}>
              {m}
            </button>
          ))}
        </div>
      </div>
      <section className="card">
        <h2>Planned comparisons</h2>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Hypothesis</th>
                <th>Comparison</th>
                <th className="num">Difference (points)</th>
                <th className="num">95% interval</th>
                <th className="num">p (Holm)</th>
              </tr>
            </thead>
            <tbody>
              {comparisons.map((r) => (
                <tr key={String(r.comparison)}>
                  <td>{r.hypothesis}</td>
                  <td>{r.comparison}</td>
                  <td className="num">{signed(Number(r.difference))}</td>
                  <td className="num">
                    {signed(Number(r.ci_low))} to {signed(Number(r.ci_high))}
                  </td>
                  <td className="num">{p(Number(r.p_holm))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className="card">
        <h2>By question category</h2>
        <Heat rows={report.categories} by="category" model={model} />
      </section>
      {report.ambiguity.length > 0 && (
        <section className="card">
          <h2>By type of ambiguity</h2>
          <p className="muted small">Exploratory: these tags were added after the results had been seen.</p>
          <Heat rows={report.ambiguity} by="ambiguity" model={model} />
        </section>
      )}
      {failures.length > 0 && (
        <section className="card">
          <h2>Wrong answers by label</h2>
          <p className="muted small">Every repeat counted. The labels come from heuristic rules.</p>
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Setup</th>
                  {failureColumns.map((c) => (
                    <th key={c} className="num">
                      {label(c)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {failures.map((r) => (
                  <tr key={String(r.setup)}>
                    <td>{r.setup}</td>
                    {failureColumns.map((c) => (
                      <td key={c} className="num">
                        {r[c]}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <Questions model={model} />
    </main>
  )
}
