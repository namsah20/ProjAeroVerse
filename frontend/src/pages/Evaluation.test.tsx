import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api, type Evaluation as Report } from '../api'
import Evaluation from './Evaluation'

afterEach(cleanup)

const report = (changes: Partial<Report> = {}): Report => ({
  run: 'final',
  about: 'The published run on the frozen test questions.',
  runs: [
    { name: 'final', about: 'The published run on the frozen test questions.' },
    { name: 'hard', about: 'A harder set.' },
  ],
  commit: 'abc1234',
  answers: 10,
  questions: 5,
  repeats: 1,
  models: ['m'],
  accuracy: [{ model: 'm', setup: 'C', execution_accuracy: 0.8, ci_low: 0.6, ci_high: 1 }],
  comparisons: [],
  categories: [],
  ambiguity: [],
  failures: [],
  ablation: [
    { variant: 'full', questions: 5, accuracy: 0.8, removes: '' },
    {
      variant: 'no_rules',
      questions: 5,
      accuracy: 0.4,
      difference: -0.4,
      ci_low: -0.6,
      ci_high: -0.2,
      only_full: 2,
      only_variant: 0,
      p_holm: 0.02,
      removes: 'the business rules',
    },
    {
      variant: 'no_joins',
      questions: 5,
      accuracy: 0.8,
      difference: 0,
      ci_low: 0,
      ci_high: 0,
      only_full: 0,
      only_variant: 0,
      p_holm: 1,
      removes: 'the legal join paths',
    },
  ],
  ablation_model: 'm',
  ...changes,
})

describe('Evaluation', () => {
  it('shows the ablation, and marks only the parts whose loss matters', async () => {
    vi.spyOn(api, 'evaluation').mockResolvedValue(report())
    vi.spyOn(api, 'questions').mockResolvedValue([])
    render(<Evaluation setups={[]} />)
    await waitFor(() => expect(screen.getByText('What each part of the layer is worth')).toBeTruthy())
    expect(screen.getByText('the business rules')).toBeTruthy()
    expect(screen.getByText('-40.0')).toBeTruthy()
    expect(screen.getAllByText(/matters/)).toHaveLength(1)
    expect(screen.getByText(/with m, once/)).toBeTruthy()
  })

  it('switches to another run and asks for its questions', async () => {
    const asked = vi
      .spyOn(api, 'evaluation')
      .mockImplementation(async (run = '') =>
        run === 'hard' ? report({ run: 'hard', about: 'A harder set.', ablation: [], ablation_model: null }) : report(),
      )
    const questions = vi.spyOn(api, 'questions').mockResolvedValue([])
    render(<Evaluation setups={[]} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Hard set' }))
    await waitFor(() => expect(screen.getByText(/A harder set\./)).toBeTruthy())
    expect(asked).toHaveBeenLastCalledWith('hard')
    expect(questions).toHaveBeenLastCalledWith('hard')
    expect(screen.queryByText('What each part of the layer is worth')).toBeNull()
    expect(screen.getByRole('button', { name: 'Hard set' }).getAttribute('aria-pressed')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: 'Frozen test set' }))
    await waitFor(() => expect(asked).toHaveBeenLastCalledWith(''))
  })

  it('has no run switch when there is one run', async () => {
    vi.spyOn(api, 'evaluation').mockResolvedValue(report({ runs: [{ name: 'final', about: '' }] }))
    vi.spyOn(api, 'questions').mockResolvedValue([])
    render(<Evaluation setups={[]} />)
    await screen.findByText('Execution accuracy')
    expect(screen.queryByRole('group', { name: 'Run' })).toBeNull()
  })
})
