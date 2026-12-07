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

describe('App', () => {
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
