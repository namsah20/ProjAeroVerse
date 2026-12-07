import { api, type Crosscheck, type MonthLoad, type Quality as Report } from '../api'
import Coverage, { monthName } from '../components/Coverage'
import { Disclosure, Loading, Tile } from '../components/common'
import { label } from '../format'
import { useAsync } from '../useAsync'

const count = (n: number) => n.toLocaleString('en-US')

function Rules({ title, rows }: { title: string; rows: Report['errors'] }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {Object.keys(rows).length === 0 && <p className="muted">None.</p>}
      <table>
        <tbody>
          {Object.entries(rows).map(([name, n]) => (
            <tr key={name}>
              <td>{label(name.replace(/^(rule|unique|required|type|reference):/, '$1: '))}</td>
              <td className="num">{count(n)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

const share = (n: number) => `${(100 * n).toFixed(2)}%`

function Months({ months }: { months: MonthLoad[] }) {
  const of = new Map(months.map((m) => [m.year * 100 + m.month, m]))
  const detail = (year: number, month: number) => {
    const m = of.get(year * 100 + month)!
    return `${monthName(month)} ${year}: ${count(m.loaded)} flights loaded, ${count(m.quarantined)} set aside, ${count(m.warnings)} warnings`
  }
  return (
    <section className="card">
      <h2>Months in the data</h2>
      <Coverage months={months.map((m) => [m.year, m.month])} detail={detail} />
      <Disclosure title="By month" summary={`${months.length} months`}>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Month</th>
                <th className="num">Rows read</th>
                <th className="num">Quarantined</th>
                <th className="num">Loaded</th>
                <th className="num">Warnings</th>
              </tr>
            </thead>
            <tbody>
              {months.map((m) => (
                <tr key={m.year * 100 + m.month}>
                  <td>
                    {monthName(m.month)} {m.year}
                  </td>
                  <td className="num">{count(m.read)}</td>
                  <td className="num">{count(m.quarantined)}</td>
                  <td className="num">{count(m.loaded)}</td>
                  <td className="num">{count(m.warnings)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Disclosure>
    </section>
  )
}

function Agreement({ check }: { check: Crosscheck }) {
  return (
    <section className="card">
      <h2>Agreement with the published aggregates</h2>
      <p className="muted small">
        The loaded flights, summed by month, airline and arrival airport, against the{' '}
        <a href={check.source} rel="noreferrer">
          BTS delay-cause table
        </a>
        , an independent publication of the same reporting. Each figure is the share of {count(check.cells)}{' '}
        cells that match exactly.
      </p>
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              <th>Year</th>
              <th className="num">Cells</th>
              {check.measures.map((m) => (
                <th className="num" key={m}>
                  {m}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {check.years.map((y) => (
              <tr key={y.year}>
                <td>
                  {y.year}
                  {y.months < 12 && <span className="muted small"> ({y.months} months)</span>}
                </td>
                <td className="num">{count(y.cells)}</td>
                {y.exact.map((e, i) => (
                  <td className="num" key={check.measures[i]}>
                    {share(e)}
                  </td>
                ))}
              </tr>
            ))}
            <tr className="total">
              <td>All</td>
              <td className="num">{count(check.cells)}</td>
              {check.exact.map((e, i) => (
                <td className="num" key={check.measures[i]}>
                  {share(e)}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  )
}

export default function Quality() {
  const quality = useAsync(api.quality, 'quality')
  if (!quality.data) return <Loading error={quality.error} retry={quality.reload} />
  const { groups, errors, warnings, contracts, months, crosscheck } = quality.data
  const total = groups[groups.length - 1]
  return (
    <main className="page">
      <h1>Data quality</h1>
      <p className="muted">What the last load read, set aside and kept, from the manifest it wrote.</p>
      <div className="tiles">
        <Tile label="Files" value={count(total.files)} />
        <Tile label="Rows read" value={count(total.rows_in)} />
        <Tile label="Rows loaded" value={count(total.passed)} />
        <Tile label="Rows quarantined" value={count(total.quarantined)} tone={total.quarantined ? 'warn' : ''} />
      </div>
      {!!months?.length && <Months months={months} />}
      {crosscheck && <Agreement check={crosscheck} />}
      <section className="card">
        <h2>By dataset</h2>
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Dataset</th>
                <th className="num">Files</th>
                <th className="num">Rows read</th>
                <th className="num">Quarantined</th>
                <th className="num">Loaded</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => (
                <tr key={g.name}>
                  <td>{g.name}</td>
                  <td className="num">{count(g.files)}</td>
                  <td className="num">{count(g.rows_in)}</td>
                  <td className="num">{count(g.quarantined)}</td>
                  <td className="num">{count(g.passed)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <div className="two">
        <Rules title="Quarantined rows, by rule" rows={errors} />
        <Rules title="Warnings, by rule (rows kept)" rows={warnings} />
      </div>
      {contracts.map((contract) => (
        <section className="card" key={contract.name}>
          <Disclosure title={`Contract: ${contract.name}`} summary={`${contract.columns} columns, ${contract.rules.length} rules`}>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Rule</th>
                    <th>On failure</th>
                    <th>Check</th>
                  </tr>
                </thead>
                <tbody>
                  {contract.rules.map((rule) => (
                    <tr key={rule.name}>
                      <td>{label(rule.name)}</td>
                      <td>
                        <span className={`badge ${rule.severity === 'warn' ? 'warn' : 'bad'}`}>
                          {rule.severity === 'warn' ? 'warn' : 'quarantine'}
                        </span>
                      </td>
                      <td>
                        <code>{rule.check}</code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Disclosure>
        </section>
      ))}
    </main>
  )
}
