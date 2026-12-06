import { useState, type ReactNode } from 'react'

export function Disclosure({ title, summary, children }: { title: string; summary?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="disclosure">
      <button className="disclosure-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span aria-hidden="true">{open ? '▾' : '▸'}</span>
        <strong>{title}</strong>
        {summary && <span className="muted">{summary}</span>}
      </button>
      {open && <div className="disclosure-body">{children}</div>}
    </div>
  )
}

export function Sql({ sql }: { sql: string }) {
  const [copied, setCopied] = useState(false)
  // Line breaks before the main clauses, for reading only.
  const shown = sql.replace(/\s+(FROM|JOIN|LEFT JOIN|WHERE|GROUP BY|HAVING|ORDER BY|LIMIT)\s+/gi, '\n$1 ')
  return (
    <div className="sql">
      <button
        onClick={() => {
          navigator.clipboard.writeText(sql).then(() => {
            setCopied(true)
            setTimeout(() => setCopied(false), 1500)
          })
        }}
      >
        {copied ? 'Copied' : 'Copy'}
      </button>
      <pre>{shown}</pre>
    </div>
  )
}

export function Loading({ error, retry }: { error: string; retry: () => void }) {
  if (error)
    return (
      <div className="notice bad" role="alert">
        {error} <button onClick={retry}>Try again</button>
      </div>
    )
  return <div className="muted pad">Loading…</div>
}

export function Tile({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className={`tile ${tone ?? ''}`}>
      <div className="tile-value">{value}</div>
      <div className="tile-label">{label}</div>
    </div>
  )
}
