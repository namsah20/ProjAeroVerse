import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { act } from 'react'

import { api, type Answer, type Entry, type Setup, type Turn as Stored } from '../api'
import Turn, { otherReadings, verdict } from './Turn'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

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

const entry = (changes: Partial<Entry>): Entry => ({
  kind: 'metric',
  name: 'on_time_rate',
  description: '',
  sql: '',
  synonyms: [],
  alternatives: [],
  null_handling: '',
  always: false,
  source: 'curated',
  ...changes,
})

const layered: Entry[] = [
  entry({ alternatives: ['On-time arrivals as a share of all scheduled flights.', 'On-time departure.'] }),
  entry({ kind: 'rule', name: 'reporting_format', always: true, alternatives: ['Proportions from 0 to 1.'] }),
  entry({ kind: 'dimension', name: 'airline_name', alternatives: ['Report the airline by its code.'] }),
  entry({ kind: 'rule', name: 'code_without_year', alternatives: ['A code without a year covers every airline.'] }),
  entry({ name: 'scheduled_flights', alternatives: ['On-time departure.', 'Count operated flights only.'] }),
]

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

  it('keeps the query the model wrote beside a wider one the chat ran', () => {
    const picked = 'SELECT month FROM t GROUP BY month ORDER BY count(*) DESC LIMIT 1'
    show({ turn: turn({ answers: [{ ...answer, widened_from: picked }] }) })
    fireEvent.click(screen.getByRole('button', { name: /How I got this/ }))
    expect(screen.queryByText(picked)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Query as the model wrote it/ }))
    expect(screen.getByText(/ORDER BY count\(\*\) DESC LIMIT 1/)).toBeTruthy()
  })

  it('takes a thumb down with a note, and a second click takes it back', async () => {
    const feedback = vi.spyOn(api, 'feedback').mockResolvedValue({ ok: true })
    show()
    fireEvent.click(screen.getByRole('button', { name: 'Wrong or unhelpful' }))
    await waitFor(() => expect(feedback).toHaveBeenCalledWith(7, 'down', ''))
    fireEvent.change(screen.getByLabelText(/What was wrong/), { target: { value: 'wrong airport' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save note' }))
    await waitFor(() => expect(feedback).toHaveBeenCalledWith(7, 'down', 'wrong airport'))
    await screen.findByText('Thanks, noted: “wrong airport”.')
    fireEvent.click(screen.getByRole('button', { name: 'Wrong or unhelpful' }))
    await waitFor(() => expect(feedback).toHaveBeenLastCalledWith(7, null, ''))
    expect(screen.getByRole('button', { name: 'Wrong or unhelpful' }).getAttribute('aria-pressed')).toBe('false')
  })

  it('shows a thumb given earlier', () => {
    show({ turn: turn({ feedback: { verdict: 'up', note: '' } }) })
    expect(screen.getByRole('button', { name: 'Good answer' }).getAttribute('aria-pressed')).toBe('true')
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

  it('offers the readings the layer set aside, and answers the one chosen in place', async () => {
    const readAgain = vi.spyOn(api, 'readAgain').mockResolvedValue({ reading: 'On-time departure', answer })
    const changed = vi.fn()
    render(
      <Turn turn={turn({ answers: [{ ...answer, entries: layered }] })} setups={setups} model="m" changed={changed} ask={vi.fn()} />,
    )
    const offered = screen.getAllByTitle('Ask again with this reading').map((b) => b.textContent)
    // Metrics and rules not applied to every question; no dimensions; no repeats; three at most.
    expect(offered).toEqual([
      'On-time arrivals as a share of all scheduled flights',
      'On-time departure',
      'A code without a year covers every airline',
    ])
    fireEvent.click(screen.getByText('On-time departure'))
    expect(readAgain).toHaveBeenCalledWith(7, 'On-time departure')
    await waitFor(() => expect(changed).toHaveBeenCalled())
  })

  it('shows an answered reading beside the answer and says whether they agree', () => {
    const other = { ...answer, rows: [[6900000]], reading: 'operated flights only' }
    show({ turn: turn({ answers: [{ ...answer, entries: layered }], readings: [{ reading: 'On-time departure', answer: other }] }), ask: vi.fn() })
    expect(screen.getByText('The readings disagree: 7,000,000 as answered, 6,900,000 under the other.')).toBeTruthy()
    expect(screen.getByText('operated flights only')).toBeTruthy()
    // A reading already answered is not offered again.
    expect(screen.getAllByTitle('Ask again with this reading').map((b) => b.textContent)).not.toContain('On-time departure')
    expect(verdict(answer, answer)).toBe('Both readings give the same result.')
    expect(verdict(answer, { ...answer, status: 'refused' })).toBe('The other reading could not be answered.')
    expect(verdict(answer, { ...answer, rows: [[1], [2]] })).toBe('The readings give different results.')
    const ranking = { ...answer, columns: ['airport', 'flights'], rows: [['ATL', 9], ['DEN', 8], ['DFW', 7]] }
    expect(verdict(ranking, { ...ranking, rows: [['ATL', 8], ['DEN', 7], ['DFW', 6]] })).toBe(
      'Both readings give the same order; only the figures differ.',
    )
    expect(verdict(ranking, { ...ranking, rows: [['ATL', 8], ['DFW', 7], ['DEN', 6]] })).toBe(
      'Both readings put ATL first; the order after it differs.',
    )
    expect(verdict(ranking, { ...ranking, rows: [['DEN', 9], ['ATL', 8]] })).toBe('The readings give different results.')
  })

  it('offers no readings before the reply is finished, and none to click while another is sent', () => {
    const entries = { answers: [{ ...answer, entries: layered }] }
    show({ turn: turn({ ...entries, chat: { ...turn().chat!, insights: undefined } }), ask: vi.fn() })
    expect(screen.queryByTitle('Ask again with this reading')).toBeNull()
    cleanup()
    show({ turn: turn(entries) })
    expect((screen.getAllByTitle('Ask again with this reading')[0] as HTMLButtonElement).disabled).toBe(true)
  })

  it('has no readings for an answer without layer entries', () => {
    expect(otherReadings(answer)).toEqual([])
  })

  it('leaves out a reading the question already asks for', () => {
    const asked = ['Best rate? Read it this way: on-time departure.']
    expect(otherReadings({ ...answer, entries: layered }, asked)).not.toContain('On-time departure')
  })

  it('offers no readings when nothing was found', () => {
    show({ turn: turn({ answers: [{ ...answer, entries: layered, rows: [] }] }), ask: vi.fn() })
    expect(screen.queryByTitle('Ask again with this reading')).toBeNull()
  })

  it('shows a note of the reply as a notice', () => {
    show({ turn: turn({ chat: { ...turn().chat!, note: 'This is the plain result.' } }) })
    expect(screen.getByText('This is the plain result.').className).toContain('notice')
  })

  it('counts the seconds while a reply is being made', () => {
    vi.useFakeTimers()
    show({ step: 'understanding' })
    expect(screen.getByText('Reading your message…').textContent).toBe('Reading your message…')
    act(() => vi.advanceTimersByTime(3000))
    expect(screen.getByText(/Reading your message…/).textContent).toBe('Reading your message… 3 s')
  })
})
