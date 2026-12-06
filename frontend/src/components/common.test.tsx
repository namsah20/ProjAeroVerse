import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { Disclosure, Loading, Sql, Tile } from './common'

afterEach(cleanup)

describe('Disclosure', () => {
  it('opens and closes', () => {
    render(
      <Disclosure title="SQL" summary="1 line">
        <p>hidden text</p>
      </Disclosure>,
    )
    const head = screen.getByRole('button', { name: /SQL/ })
    expect(head.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByText('hidden text')).toBeNull()
    fireEvent.click(head)
    expect(head.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByText('hidden text')).toBeTruthy()
    fireEvent.click(head)
    expect(screen.queryByText('hidden text')).toBeNull()
  })
})

describe('Sql', () => {
  it('breaks lines before the main clauses for reading, and copies the query as written', async () => {
    const write = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: write }, configurable: true })
    const sql = 'SELECT a FROM t WHERE b = 1 ORDER BY a'
    const { container } = render(<Sql sql={sql} />)
    expect(container.querySelector('pre')?.textContent).toBe('SELECT a\nFROM t\nWHERE b = 1\nORDER BY a')
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }))
    expect(write).toHaveBeenCalledWith(sql)
    await waitFor(() => expect(screen.getByRole('button', { name: 'Copied' })).toBeTruthy())
  })
})

describe('Loading', () => {
  it('shows that it is loading', () => {
    render(<Loading error="" retry={() => {}} />)
    expect(screen.getByText('Loading…')).toBeTruthy()
  })

  it('shows an error with a way to try again', () => {
    const retry = vi.fn()
    render(<Loading error="Could not reach the server" retry={retry} />)
    expect(screen.getByRole('alert').textContent).toContain('Could not reach the server')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(retry).toHaveBeenCalledOnce()
  })
})

describe('Tile', () => {
  it('shows a value and its label', () => {
    render(<Tile label="flights" value="7,000,000" tone="good" />)
    expect(screen.getByText('7,000,000')).toBeTruthy()
    expect(screen.getByText('flights')).toBeTruthy()
  })
})
