import { api, type Quality as Report } from '../api'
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

export default function Quality() {
  const quality = useAsync(api.quality, 'quality')
  if (!quality.data) return <Loading error={quality.error} retry={quality.reload} />
  const { groups, errors, warnings, contracts } = quality.data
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
