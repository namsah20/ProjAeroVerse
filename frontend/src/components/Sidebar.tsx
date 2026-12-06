import { useState } from 'react'

import { api, type ConversationRow } from '../api'

function Item({ row, active, changed }: { row: ConversationRow; active: boolean; changed: () => void }) {
  const [mode, setMode] = useState<'show' | 'rename' | 'delete'>('show')
  const [title, setTitle] = useState(row.title)

  if (mode === 'rename')
    return (
      <li>
        <form
          onSubmit={(event) => {
            event.preventDefault()
            if (!title.trim()) return
            api.update(row.id, { title: title.trim() }).then(() => {
              setMode('show')
              changed()
            })
          }}
        >
          <input autoFocus aria-label="New title" value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)} />
          <button type="submit">Save</button>
        </form>
      </li>
    )

  if (mode === 'delete')
    return (
      <li className="confirm">
        <span>Delete this conversation?</span>
        <button
          className="danger"
          onClick={() =>
            api.remove(row.id).then(() => {
              if (active) window.location.hash = '#/'
              changed()
            })
          }
        >
          Delete
        </button>
        <button onClick={() => setMode('show')}>Keep</button>
      </li>
    )

  return (
    <li className={active ? 'active' : ''}>
      <a href={`#/c/${row.id}`}>{row.title}</a>
      <span className="item-actions">
        <button
          title={row.saved ? 'Remove from saved' : 'Save'}
          aria-label={row.saved ? 'Remove from saved' : 'Save'}
          onClick={() => api.update(row.id, { saved: !row.saved }).then(changed)}
        >
          {row.saved ? '★' : '☆'}
        </button>
        <button title="Rename" aria-label="Rename" onClick={() => setMode('rename')}>
          ✎
        </button>
        <button title="Delete" aria-label="Delete" onClick={() => setMode('delete')}>
          ✕
        </button>
      </span>
    </li>
  )
}

export default function Sidebar({
  rows,
  current,
  changed,
}: {
  rows: ConversationRow[]
  current: number | null
  changed: () => void
}) {
  const groups = [
    ['Saved', rows.filter((r) => r.saved)],
    ['Recent', rows.filter((r) => !r.saved)],
  ] as const
  return (
    <aside className="sidebar">
      <a className="button primary" href="#/">
        + New conversation
      </a>
      {groups.map(([title, list]) => (
        <section key={title}>
          <h2>{title}</h2>
          {list.length === 0 && <p className="muted small">None yet</p>}
          <ul>
            {list.map((row) => (
              <Item key={row.id} row={row} active={row.id === current} changed={changed} />
            ))}
          </ul>
        </section>
      ))}
    </aside>
  )
}
