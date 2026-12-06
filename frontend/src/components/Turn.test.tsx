import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, type Answer, type Setup, type Turn as Stored } from '../api'
import Turn from './Turn'

afterEach(cleanup)

const setups: Setup[] = [
  { id: 'A', label: 'Bare schema', about: '' },
  { id: 'C', label: 'Curated layer', about: '' },
]

const answer: Answer = {
  question: 'How many flights?',
  setup: 'C',
  model: 'm',
  status: 'ok',
  sql: 'SELECT count(*) AS flights FROM fact_flight WHERE year = 2025',
  reading: 'all flights of 2025',
  refusal: '',
  error: '',
  attempts: 2,
  columns: ['flights'],
  rows: [[7000000]],
  truncated: false,
  context_tokens: 100,
  entries: [],
  input_tokens: 10,
  output_tokens: 5,
  cost_usd: 0.001,
  cached: false,
  total_seconds: 1,
  chart: { kind: 'tiles', tiles: [{ label: 'flights', value: 7000000, percent: false }] },
  notes: ['Winter 2023 is only partly loaded.'],
}

const turn = (changes: Partial<Stored> = {}): Stored => ({
  id: 7,
  question: 'How many flights?',
  answers: [answer],
  chat: {
    kind: 'data',
    setup: 'C',
    model: 'm',
    question: 'How many flights were there in 2025?',
    rewritten: true,
    text: 'There were 7,000,000 flights in 2025.',
    insights: ['That is about 19,000 a day.'],
    followups: [],
    cost_usd: 0.0003,
  },
  ...changes,
})

const show = (props: Partial<Parameters<typeof Turn>[0]> = {}) =>
  render(<Turn turn={turn()} setups={setups} model="m" changed={() => {}} {...props} />)

describe('Turn', () => {
  it('shows the question, the wording, the insights, the figure and the gaps', () => {
    show()
    expect(screen.getByText('How many flights?', { selector: '.question' })).toBeTruthy()
    expect(screen.getByText('Understood as: How many flights were there in 2025?')).toBeTruthy()
    expect(screen.getByText('There were 7,000,000 flights in 2025.')).toBeTruthy()
    expect(screen.getByText('That is about 19,000 a day.')).toBeTruthy()
    expect(screen.getByText('7,000,000')).toBeTruthy()
    expect(screen.getByText('Winter 2023 is only partly loaded.')).toBeTruthy()
  })

  it('keeps the workings behind a disclosure and shows them on request', () => {
    show()
    expect(screen.queryByText(/The query needed 2 drafts/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /How I got this/ }))
    expect(screen.getByText('The query needed 2 drafts.')).toBeTruthy()
    expect(screen.getByText('all flights of 2025')).toBeTruthy()
    expect(screen.getByText(/reading and wording: \$0\.0003/)).toBeTruthy()
  })

  it('shows the step while a reply is being made, and no workings yet', () => {
    show({ step: 'querying' })
    expect(screen.getByText('Writing and running the query…')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /How I got this/ })).toBeNull()
  })

  it('offers a retry when no full reply came, and shows the error', () => {
    const retry = vi.fn()
    show({
      turn: turn({ answers: [], chat: null }),
      error: 'The model could not be reached.',
      retry,
    })
    expect(screen.getByRole('alert').textContent).toBe('The model could not be reached.')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(retry).toHaveBeenCalledOnce()
  })

  it('does not draw a result that is all missing values', () => {
    show({ turn: turn({ answers: [{ ...answer, rows: [[null]] }] }) })
    expect(screen.queryByText('null')).toBeNull()
  })

  it('offers only the setups that have not answered yet, and asks the one that is chosen', async () => {
    const asked = vi.spyOn(api, 'answer').mockResolvedValue(undefined as never)
    const changed = vi.fn()
    show({ changed })
    const choose = screen.getByLabelText('Compare with another setup') as HTMLSelectElement
    expect([...choose.options].map((o) => o.value)).toEqual(['', 'A'])
    fireEvent.change(choose, { target: { value: 'A' } })
    await waitFor(() => expect(changed).toHaveBeenCalledOnce())
    expect(asked).toHaveBeenCalledWith(7, 'A', 'm', true)
  })

  it('shows why a comparison failed', async () => {
    vi.spyOn(api, 'answer').mockRejectedValue(new Error('Too many requests'))
    show()
    fireEvent.change(screen.getByLabelText('Compare with another setup'), { target: { value: 'A' } })
    await waitFor(() => expect(screen.getByText('Too many requests')).toBeTruthy())
  })
})
