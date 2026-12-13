import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api } from './api'
import App from './App'

afterEach(() => {
  cleanup()
  localStorage.clear()
  delete document.documentElement.dataset.theme
})

Element.prototype.scrollIntoView = () => {}

const STATUS = {
  run: 'public',
  setups: [],
  models: ['m'],
  spent_usd: 0,
  budget_usd: 5,
  key_present: true,
  max_question_chars: 500,
  suggestions: [],
  chat: { setup: 'C', model: 'm' },
}

describe('App', () => {
  it('shows the online notice to every visitor, open until closed once', async () => {
    vi.spyOn(api, 'conversations').mockResolvedValue([])
    vi.spyOn(api, 'status').mockResolvedValue({ ...STATUS, notice: ['About 160 questions a day.'] })
    render(<App />)
    expect(await screen.findByText('About 160 questions a day.')).toBeTruthy()
    const notice = screen.getByText('About this online demo').closest('details')!
    expect(notice.open).toBe(true)
    cleanup()
    localStorage.setItem('aeroverse-notice', 'closed')
    render(<App />)
    await screen.findByText('About this online demo')
    expect(screen.getByText('About this online demo').closest('details')!.open).toBe(false)
  })

  it('shows no notice on this machine', async () => {
    vi.spyOn(api, 'conversations').mockResolvedValue([])
    vi.spyOn(api, 'status').mockResolvedValue(STATUS)
    render(<App />)
    await screen.findByText('Model ready')
    expect(screen.queryByText('About this online demo')).toBeNull()
  })

  it('steps through the themes from the one button of narrow screens, as the wide choice does', () => {
    vi.spyOn(api, 'status').mockReturnValue(new Promise(() => {}))
    vi.spyOn(api, 'conversations').mockResolvedValue([])
    render(<App />)
    const cycle = screen.getByRole('button', { name: 'Theme: System. Change it' })
    fireEvent.click(cycle)
    expect(document.documentElement.dataset.theme).toBe('light')
    fireEvent.click(screen.getByRole('button', { name: 'Theme: Light. Change it' }))
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(screen.getByRole('button', { name: 'Dark' }).getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: 'Theme: Dark. Change it' }))
    expect(document.documentElement.dataset.theme).toBeUndefined()
    expect(localStorage.getItem('aeroverse-theme')).toBe('system')
  })
})
