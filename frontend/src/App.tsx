import { useEffect, useState } from 'react'

import { api } from './api'
import { Monitor, Moon, Plane, Sun } from './components/icons'
import Chat from './pages/Chat'
import Evaluation from './pages/Evaluation'
import Layers from './pages/Layers'
import Quality from './pages/Quality'
import { useAsync } from './useAsync'

type Theme = 'light' | 'dark' | 'system'
const THEMES: Theme[] = ['light', 'dark', 'system']
const named = (theme: Theme) => theme[0].toUpperCase() + theme.slice(1)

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

const NOTICE_KEY = 'aeroverse-notice'

/** What a visitor of the online demo should know. Open until they close it once. */
function Notice({ points }: { points: string[] }) {
  const [open, setOpen] = useState(() => localStorage.getItem(NOTICE_KEY) !== 'closed')
  return (
    <details
      className="notice"
      open={open}
      onToggle={(event) => {
        const now = event.currentTarget.open
        setOpen(now)
        localStorage.setItem(NOTICE_KEY, now ? 'open' : 'closed')
      }}
    >
      <summary>About this online demo</summary>
      <ul>
        {points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
    </details>
  )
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
            <span className="health">
              <span className={status.data.key_present ? 'light ok' : 'light warn'} aria-hidden="true" />
              {status.data.key_present ? 'Model ready' : 'No API key: cached answers only'}
            </span>
          )}
          <div className="segmented theme-choice" role="group" aria-label="Theme">
            {THEMES.map((option) => (
              <button key={option} aria-pressed={theme === option} onClick={() => setTheme(option)}>
                {named(option)}
              </button>
            ))}
          </div>
          {/* On a narrow screen, one button steps through the same three choices. */}
          <button
            className="icon-button theme-cycle"
            aria-label={`Theme: ${named(theme)}. Change it`}
            title={`Theme: ${named(theme)}`}
            onClick={() => setTheme(THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length])}
          >
            {theme === 'light' ? <Sun /> : theme === 'dark' ? <Moon /> : <Monitor />}
          </button>
        </div>
      </header>

      {status.error && (
        <div className="banner" role="alert">
          {status.error} <button onClick={status.reload}>Check again</button>
        </div>
      )}

      {status.data?.notice?.length ? <Notice points={status.data.notice} /> : null}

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
