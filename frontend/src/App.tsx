import { useEffect, useState } from 'react'

import { api } from './api'
import { Plane } from './components/icons'
import Chat from './pages/Chat'
import Evaluation from './pages/Evaluation'
import Layers from './pages/Layers'
import Quality from './pages/Quality'
import { useAsync } from './useAsync'

type Theme = 'light' | 'dark' | 'system'

const PAGES = [
  { route: '', title: 'Chat' },
  { route: 'layers', title: 'Semantic layer' },
  { route: 'quality', title: 'Data quality' },
  { route: 'evaluation', title: 'Evaluation' },
]

function useRoute() {
  const read = () => window.location.hash.replace(/^#\/?/, '')
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const changed = () => setRoute(read())
    window.addEventListener('hashchange', changed)
    return () => window.removeEventListener('hashchange', changed)
  }, [])
  return route
}

function useTheme(): [Theme, (theme: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem('aeroverse-theme') as Theme | null) ?? 'system',
  )
  useEffect(() => {
    localStorage.setItem('aeroverse-theme', theme)
    if (theme === 'system') delete document.documentElement.dataset.theme
    else document.documentElement.dataset.theme = theme
  }, [theme])
  return [theme, setTheme]
}

export default function App() {
  const route = useRoute()
  const [theme, setTheme] = useTheme()
  const status = useAsync(api.status, 'status')
  const [page, argument] = route.split('/')
  const onChat = page === '' || page === 'c'

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/">
          <span className="brand-mark" aria-hidden="true">
            <Plane />
          </span>
          <span className="brand-name">AeroVerse</span>
        </a>
        <nav>
          {PAGES.map((item) => {
            const active = item.route === '' ? onChat : page === item.route
            return (
              <a key={item.route} href={`#/${item.route}`} aria-current={active ? 'page' : undefined}>
                {item.title}
              </a>
            )
          })}
        </nav>
        <div className="topbar-end">
          {status.data && (
            <span className="health" title="Spent on model calls, of the budget cap in the run config">
              <span className={status.data.key_present ? 'light ok' : 'light warn'} aria-hidden="true" />
              {status.data.key_present ? 'Model ready' : 'No API key: cached answers only'} · $
              {status.data.spent_usd.toFixed(2)} of ${status.data.budget_usd.toFixed(2)}
            </span>
          )}
          <div className="segmented" role="group" aria-label="Theme">
            {(['light', 'dark', 'system'] as const).map((option) => (
              <button key={option} aria-pressed={theme === option} onClick={() => setTheme(option)}>
                {option[0].toUpperCase() + option.slice(1)}
              </button>
            ))}
          </div>
        </div>
      </header>

      {status.error && (
        <div className="banner" role="alert">
          {status.error} <button onClick={status.reload}>Check again</button>
        </div>
      )}

      {onChat && (
        <Chat
          status={status.data}
          conversationId={page === 'c' ? Number(argument) : null}
          onSpent={status.reload}
        />
      )}
      {page === 'layers' && <Layers />}
      {page === 'quality' && <Quality />}
      {page === 'evaluation' && <Evaluation setups={status.data?.setups ?? []} />}
    </div>
  )
}
