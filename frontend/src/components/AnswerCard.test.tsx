import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import type { Answer } from '../api'
import AnswerCard, { Result } from './AnswerCard'

afterEach(cleanup)

const answer = (changes: Partial<Answer> = {}): Answer => ({
  question: 'How many flights?',
  setup: 'C',
  model: 'gemini-3.8-flash',
  status: 'ok',
  sql: 'SELECT count(*) AS flights FROM fact_flight',
  reading: 'all flights in the data',
  refusal: '',
  error: '',
  attempts: 1,
  columns: ['flights'],
  rows: [[21090400]],
  truncated: false,
  context_tokens: 1200,
  entries: [],
  input_tokens: 1500,
  output_tokens: 40,
  cost_usd: 0.0012,
  cached: false,
  total_seconds: 1.234,
  chart: { kind: 'tiles', tiles: [{ label: 'flights', value: 21090400, percent: false }] },
  ...changes,
})

describe('AnswerCard', () => {
  it('shows a finished answer, how it was read and what it cost', () => {
    render(<AnswerCard answer={answer()} setup={{ id: 'C', label: 'Curated layer', about: '' }} />)
    expect(screen.getByText('Curated layer')).toBeTruthy()
    expect(screen.getByText('✓ Ran')).toBeTruthy()
    expect(screen.getByText('all flights in the data')).toBeTruthy()
    expect(screen.getByText('21,090,400')).toBeTruthy()
    expect(screen.getByText(/\$0\.0012/)).toBeTruthy()
  })

  it('says when an answer came from the cache for nothing', () => {
    render(<AnswerCard answer={answer({ cached: true, cost_usd: 0 })} />)
    expect(screen.getByText(/replayed from the cache, no cost/)).toBeTruthy()
  })

  it('shows what the question asks for that the data does not hold', () => {
    render(<AnswerCard answer={answer({ notes: ['Winter 2023 is only partly loaded.'] })} />)
    const note = screen.getByText('Winter 2023 is only partly loaded.')
    expect(note.className).toContain('warn')
  })

  it('shows a refusal and no result', () => {
    render(<AnswerCard answer={answer({ status: 'refused', refusal: 'No weather in the data.', rows: [], sql: '' })} />)
    expect(screen.getByText('! Refused')).toBeTruthy()
    expect(screen.getByText('No weather in the data.')).toBeTruthy()
    expect(screen.queryByText('21,090,400')).toBeNull()
  })

  it('shows the error of a query that failed', () => {
    render(<AnswerCard answer={answer({ status: 'bad_sql', error: 'Binder Error: no such column', rows: [] })} />)
    expect(screen.getByText('✕ Query failed')).toBeTruthy()
    expect(screen.getByText('Binder Error: no such column')).toBeTruthy()
  })

  it('tells that a second draft was needed and that the rows were cut off', () => {
    render(<AnswerCard answer={answer({ attempts: 2, truncated: true })} />)
    expect(screen.getByText('after 2 drafts')).toBeTruthy()
    expect(screen.getByText('Truncated at the row limit')).toBeTruthy()
  })

  it('lists the layer entries that were given to the model', () => {
    render(
      <AnswerCard
        answer={answer({
          entries: [
            { kind: 'metric', name: 'on_time_rate', description: 'Share arriving on time', sql: 'avg(x)', synonyms: [], alternatives: [], null_handling: '', always: false, source: '' },
          ],
        })}
      />,
    )
    expect(screen.getByText('1 layer entries')).toBeTruthy()
  })
})

describe('Result', () => {
  const bars = answer({
    columns: ['carrier', 'flights'],
    rows: [['Delta', 100], ['United', 80]],
    chart: { kind: 'bar', label: 'carrier', clipped: false, categories: ['Delta', 'United'], measures: [{ name: 'flights', percent: false, values: [100, 80] }] },
  })

  it('says so when the query returned no rows', () => {
    render(<Result answer={answer({ rows: [], chart: null })} />)
    expect(screen.getByText('The query returned no rows.')).toBeTruthy()
  })

  it('falls back to a table when there is nothing to draw', () => {
    render(<Result answer={answer({ columns: ['carrier', 'note'], rows: [['Delta', null]], chart: null })} />)
    expect(screen.getByRole('table')).toBeTruthy()
    expect(screen.getByText('null')).toBeTruthy()
  })

  it('switches between the chart and the table', () => {
    render(<Result answer={bars} />)
    expect(screen.getByText('flights by carrier')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Table' }))
    expect(screen.getByRole('table')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Chart' }))
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('offers a choice of measure only when there are several', () => {
    const two = answer({
      ...bars,
      chart: { kind: 'bar', label: 'carrier', clipped: true, categories: ['Delta', 'United'], measures: [
        { name: 'flights', percent: false, values: [100, 80] },
        { name: 'on_time_rate', percent: true, values: [80, 70] },
      ] },
    })
    const { unmount } = render(<Result answer={bars} />)
    expect(screen.queryByLabelText('Measure')).toBeNull()
    unmount()
    render(<Result answer={two} />)
    expect(screen.getByText(/first 2 rows drawn/)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Measure'), { target: { value: '1' } })
    expect(screen.getByText(/on time rate by carrier/)).toBeTruthy()
    expect(screen.getByText('80%')).toBeTruthy()
  })

  it('draws a line for a series over time', () => {
    const line = answer({
      columns: ['year', 'rate'],
      rows: [[2023, 70], [2024, 71], [2025, 72]],
      chart: { kind: 'line', label: 'year', clipped: false, categories: ['2023', '2024', '2025'], measures: [{ name: 'rate', percent: true, values: [70, 71, 72] }] },
    })
    render(<Result answer={line} />)
    expect(screen.getByRole('img').getAttribute('aria-label')).toBe('rate over 3 points')
  })
})
