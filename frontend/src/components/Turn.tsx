import { useState } from 'react'

import { api, type Answer, type Setup, type Step, type Turn as Stored } from '../api'
import AnswerCard, { Gaps, Meaning, Result, Spent } from './AnswerCard'
import { Disclosure, Sql } from './common'

const STEPS: Record<Step, string> = {
  understanding: 'Reading your message…',
  querying: 'Writing and running the query…',
  writing: 'Reading the result…',
}

/** How the answer was reached: the reading, the query and what the model was given. */
function Workings({ turn, answer, setup }: { turn: Stored; answer: Answer; setup?: Setup }) {
  return (
    <Disclosure title="How I got this" summary={`${setup?.label ?? answer.setup} · ${answer.model}`}>
      <div className="workings">
        {answer.reading && (
          <p className="reading">
            <span className="muted">How the question was read</span>
            {answer.reading}
          </p>
        )}
        {answer.attempts > 1 && <div className="muted small">The query needed {answer.attempts} drafts.</div>}
        {answer.error && <div className="notice bad">{answer.error}</div>}
        {answer.sql && <Sql sql={answer.sql} />}
        <Meaning answer={answer} />
        <div className="muted small">
          Query: <Spent answer={answer} />
          {!!turn.chat?.cost_usd && ` · reading and wording: $${turn.chat.cost_usd.toFixed(4)}`}
        </div>
      </div>
    </Disclosure>
  )
}

/** Ask the same question of other setups, to see what their context changes. */
function Compare({
  turn,
  setups,
  model,
  changed,
}: {
  turn: Stored
  setups: Setup[]
  model: string
  changed: () => void
}) {
  const [asking, setAsking] = useState('')
  const [error, setError] = useState('')
  const asked = new Set(turn.answers.map((a) => a.setup))
  const left = setups.filter((s) => !asked.has(s.id))
  const others = turn.answers.filter((a) => a.setup !== turn.chat?.setup || a.model !== turn.chat?.model)

  async function ask(setup: string) {
    setAsking(setup)
    setError('')
    try {
      await api.answer(turn.id, setup, model, true)
      changed()
    } catch (reason) {
      setError((reason as Error).message)
    }
    setAsking('')
  }

  return (
    <>
      {left.length > 0 && (
        <select
          className="compare"
          aria-label="Compare with another setup"
          value=""
          disabled={!!asking}
          onChange={(e) => ask(e.target.value)}
        >
          <option value="" disabled>
            {asking ? `Asking setup ${asking}…` : 'Compare with another setup'}
          </option>
          {left.map((s) => (
            <option key={s.id} value={s.id}>
              {s.id}: {s.label}
            </option>
          ))}
        </select>
      )}
      {error && <div className="notice bad">{error}</div>}
      {others.length > 0 && (
        <div className="answers split">
          {others.map((a) => (
            <AnswerCard key={a.setup + a.model} answer={a} setup={setups.find((s) => s.id === a.setup)} />
          ))}
        </div>
      )}
    </>
  )
}

export default function Turn({
  turn,
  setups,
  model,
  step,
  error,
  retry,
  changed,
}: {
  turn: Stored
  setups: Setup[]
  model: string
  step?: Step // set while the reply is being made
  error?: string
  retry?: () => void
  changed: () => void
}) {
  const chat = turn.chat
  const answer = turn.answers.find((a) => a.setup === chat?.setup && a.model === chat?.model)
  const finished = chat?.insights !== undefined
  const worthDrawing = answer?.status === 'ok' && answer.rows.some((row) => row.some((cell) => cell !== null))

  return (
    <section className="turn">
      <div className="question">{turn.question}</div>
      <div className="reply" aria-live="polite">
        <span className="brand-dot" aria-hidden="true" />
        <div className="reply-body">
          {chat?.rewritten && <div className="understood">Understood as: {chat.question}</div>}
          {chat?.text && <p className="say">{chat.text}</p>}
          {!!chat?.insights?.length && (
            <ul className="insights">
              {chat.insights.map((insight) => (
                <li key={insight}>{insight}</li>
              ))}
            </ul>
          )}
          {step && <div className="muted working">{STEPS[step]}</div>}
          {worthDrawing && (
            <div className="card">
              <Result answer={answer} />
              {answer.truncated && <div className="badge warn">Truncated at the row limit</div>}
            </div>
          )}
          {answer && <Gaps answer={answer} />}
          {chat?.note && <div className="muted small">{chat.note}</div>}
          {error && (
            <div className="notice bad" role="alert">
              {error}
            </div>
          )}
          {!step && !finished && retry && (
            <div className="muted">
              This message got no full reply. <button onClick={retry}>Try again</button>
            </div>
          )}
          {answer && !step && <Workings turn={turn} answer={answer} setup={setups.find((s) => s.id === answer.setup)} />}
          {answer && !step && <Compare turn={turn} setups={setups} model={model} changed={changed} />}
        </div>
      </div>
    </section>
  )
}
