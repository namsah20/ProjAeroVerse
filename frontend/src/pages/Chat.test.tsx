import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, type Status } from '../api'
import Chat from './Chat'

afterEach(cleanup)

// jsdom lays nothing out, so it has no scrolling.
Element.prototype.scrollIntoView = () => {}

const status: Status = {
  run: 'final',
  setups: [
    { id: 'A', label: 'Bare schema', about: 'Tables, columns and types only.' },
    { id: 'C', label: 'Curated layer', about: 'A slice of the curated semantic layer.' },
  ],
  models: ['m1', 'm2'],
  spent_usd: 0,
  budget_usd: 1,
  key_present: true,
  max_question_chars: 500,
  suggestions: ['How many flights were there in 2025?'],
  chat: { setup: 'C', model: 'm1' },
}

describe('Chat', () => {
  it('keeps the experiment settings folded away, naming what is in use', async () => {
    vi.spyOn(api, 'conversations').mockResolvedValue([])
    render(<Chat status={status} conversationId={null} onSpent={() => {}} />)
    const toggle = screen.getByRole('button', { name: /Experiment settings/ })
    expect(toggle.textContent).toContain('C: Curated layer · m1')
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByLabelText('Context')).toBeNull()

    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByText(/the chat starts with C/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Context'), { target: { value: 'A' } })
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'm2' } })
    expect(toggle.textContent).toContain('A: Bare schema · m2')
    expect(screen.getByText(/Tables, columns and types only\./)).toBeTruthy()
    await screen.findByText('Talk to the flight data')
  })
})
