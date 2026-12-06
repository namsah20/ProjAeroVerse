import { useState } from 'react'

import { api } from '../api'
import { Loading } from '../components/common'
import { label } from '../format'
import { useAsync } from '../useAsync'

const KINDS = ['all', 'metric', 'dimension', 'rule', 'join', 'table']

export default function Layers() {
  const layers = useAsync(api.layers, 'layers')
  const [which, setWhich] = useState(0)
  const [kind, setKind] = useState('all')
  const [search, setSearch] = useState('')
  if (!layers.data) return <Loading error={layers.error} retry={layers.reload} />

  const layer = layers.data[which]
  const needle = search.trim().toLowerCase()
  const found = layer.entries.filter((e) =>
    [e.name.replace(/_/g, ' '), e.description, e.sql, ...e.synonyms].join(' ').toLowerCase().includes(needle),
  )
  const shown = found.filter((e) => kind === 'all' || e.kind === kind)

  return (
    <main className="page">
      <h1>Semantic layer</h1>
      <p className="muted">
        The agreed meaning of the data, kept as YAML in <code>{layer.directory}/</code>.
      </p>
      <div className="toolbar">
        <div className="segmented" role="group" aria-label="Layer">
          {layers.data.map((item, i) => (
            <button key={item.setup} aria-pressed={i === which} onClick={() => setWhich(i)}>
              {item.title} ({item.entries.length})
            </button>
          ))}
        </div>
        <input type="search" aria-label="Search" placeholder="Search names, synonyms, SQL…" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      <div className="chips">
        {KINDS.map((k) => (
          <button key={k} aria-pressed={k === kind} onClick={() => setKind(k)}>
            {k} ({k === 'all' ? found.length : found.filter((e) => e.kind === k).length})
          </button>
        ))}
      </div>
      {shown.length === 0 && <p className="muted">Nothing matches.</p>}
      <div className="grid-cards">
        {shown.map((entry) => (
          <article className="card" key={entry.name}>
            <header>
              <span className="badge">{entry.kind}</span>
              <strong>{label(entry.name)}</strong>
              {entry.always && <span className="badge setup">always included</span>}
            </header>
            <p>{entry.description}</p>
            {entry.sql && <pre>{entry.sql}</pre>}
            {entry.null_handling && <p className="small">Missing values: {entry.null_handling}</p>}
            {entry.synonyms.length > 0 && <p className="small muted">Also called: {entry.synonyms.join(', ')}</p>}
            {entry.alternatives.length > 0 && (
              <p className="small muted">Other readings, not shown to the model: {entry.alternatives.join('; ')}</p>
            )}
          </article>
        ))}
      </div>
    </main>
  )
}
