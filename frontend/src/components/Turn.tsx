import { useEffect, useState } from 'react'

import { api, type Answer, type Feedback, type Reading, type Setup, type Step, type Turn as Stored } from '../api'
import { formatCell } from '../format'
import AnswerCard, { Gaps, Meaning, Result, Spent } from './AnswerCard'
import { Disclosure, Sql } from './common'
import { Plane, ThumbDown, ThumbUp } from './icons'

const STEPS: Record<Step, string> = {
  understanding: 'Reading your message…',
  querying: 'Writing and running the query…',
  writing: 'Reading the result…',
}

const MOST_READINGS = 3

/**
 * Readings the layer set aside for the metrics and rules this answer used, such as the on-time
 * rate over all scheduled flights. Rules applied to every question (the number format) are left
 * out, and so is a reading the question already asks for.
 */
export function otherReadings(answer: Answer, asked: string[] = []): string[] {
  const said = asked.join(' ').toLowerCase()
  const found = answer.entries
    .filter((e) => e.kind === 'metric' || (e.kind === 'rule' && !e.always))
    .flatMap((e) => e.alternatives)
    .map((a) => a.trim().replace(/\.$/, ''))
    .filter((a) => a && !said.includes(a.toLowerCase()))
  return [...new Set(found)].slice(0, MOST_READINGS)
}

/** Seconds since `running` became true, counted while it stays true. */
function useElapsed(running: boolean): number {
  const [seconds, setSeconds] = useState(0)
  useEffect(() => {
    setSeconds(0)
    if (!running) return
    const start = Date.now()
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - start) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [running])
  return seconds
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
        {answer.widened_from && (
          <Disclosure title="Query as the model wrote it" summary="picked the top row only">
            <p className="muted small">
              The model&apos;s query returned the name alone. The chat ran it again with the figure it
              was ranked by and the next rows, so the reply can say how far ahead it was.
            </p>
            <Sql sql={answer.widened_from} />
          </Disclosure>
        )}
        <Meaning answer={answer} />
        <div className="muted small">
          Query: <Spent answer={answer} />
          {!!turn.chat?.cost_usd && ` · reading and wording: $${turn.chat.cost_usd.toFixed(4)}`}
        </div>
      </div>
    </Disclosure>
  )
}

/** Whether two readings agree, said plainly; one figure each is compared directly. */
export function verdict(main: Answer, other: Answer): string {
  if (other.status !== 'ok') return 'The other reading could not be answered.'
  if (JSON.stringify(main.rows) === JSON.stringify(other.rows)) return 'Both readings give the same result.'
  const one = (a: Answer) => (a.rows.length === 1 && a.rows[0].length === 1 ? a.rows[0][0] : undefined)
  const [first, second] = [one(main), one(other)]
  if (typeof first === 'number' && typeof second === 'number')
    return `The readings disagree: ${formatCell(first, main.columns[0])} as answered, ${formatCell(second, other.columns[0])} under the other.`
  // A ranking: a label, then its figure. Say whether the order changed, not only the figures.
  const ranked = (a: Answer) => a.rows.length > 1 && a.rows[0].length > 1
  if (ranked(main) && ranked(other)) {
    const order = (a: Answer) => JSON.stringify(a.rows.map((row) => row[0]))
    if (order(main) === order(other)) return 'Both readings give the same order; only the figures differ.'
    if (main.rows[0][0] === other.rows[0][0])
      return `Both readings put ${formatCell(main.rows[0][0], main.columns[0])} first; the order after it differs.`
  }
  return 'The readings give different results.'
}

/** The answer as given beside the answer under another reading. */
function TwoReadings({ main, other }: { main: Answer; other: Reading }) {
  const said = verdict(main, other.answer)
  return (
    <div className="two-readings" aria-label={`Two readings: ${other.reading}`}>
      <div className={said.startsWith('Both') ? 'verdict same' : 'verdict'}>{said}</div>
      <div className="answers split">
        <div className="card reading-card">
          <div className="reading-name">As answered</div>
          <p className="muted small">{main.reading}</p>
          <Result answer={main} />
        </div>
        <div className="card reading-card">
          <div className="reading-name">{other.reading}</div>
          <p className="muted small">{other.answer.reading}</p>
          {other.answer.status === 'ok' ? (
            <Result answer={other.answer} />
          ) : (
            <div className="notice warn">{other.answer.refusal || other.answer.error || 'No result.'}</div>
          )}
        </div>
      </div>
    </div>
  )
}

/** A thumb up or down on the reply, kept in the local history; a thumb down asks what was wrong. */
function Thumbs({ turn, chat }: { turn: Stored; chat: NonNullable<Stored['chat']> }) {
  const [given, setGiven] = useState<Feedback | null>(turn.feedback ?? null)
  const [note, setNote] = useState(turn.feedback?.note ?? '')
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState('')

  async function keep(verdict: Feedback['verdict'] | null, said = '') {
    setError('')
    try {
      await api.feedback(turn.id, verdict, said)
      setGiven(verdict ? { verdict, note: said } : null)
    } catch (reason) {
      setError((reason as Error).message)
    }
  }

  const toggle = (verdict: Feedback['verdict']) => {
    const off = given?.verdict === verdict
    setAsking(!off && verdict === 'down')
    void keep(off ? null : verdict)
  }

  return (
    <div className="answer-foot">
      <button
        className="icon-button"
        aria-label="Good answer"
        title="Good answer"
        aria-pressed={given?.verdict === 'up'}
        onClick={() => toggle('up')}
      >
        <ThumbUp />
      </button>
      <button
        className="icon-button"
        aria-label="Wrong or unhelpful"
        title="Wrong or unhelpful"
        aria-pressed={given?.verdict === 'down'}
        onClick={() => toggle('down')}
      >
        <ThumbDown />
      </button>
      {given && !asking && <span className="muted small">Thanks, noted{given.note ? `: “${given.note}”` : ''}.</span>}
      {error && <span className="notice bad small">{error}</span>}
      <span className="answer-meta">
        {chat.setup} · {chat.model}
      </span>
      {asking && (
        <form
          className="feedback-box"
          onSubmit={(event) => {
            event.preventDefault()
            setAsking(false)
            void keep('down', note.trim())
          }}
        >
          <label htmlFor={`feedback-${turn.id}`}>What was wrong? (optional, kept on this machine)</label>
          <textarea
            id={`feedback-${turn.id}`}
            rows={2}
            maxLength={500}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="feedback-actions">
            <button type="button" onClick={() => setAsking(false)}>
              Skip
            </button>
            <button className="primary">Save note</button>
          </div>
        </form>
      )}
    </div>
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
  ask,
  changed,
}: {
  turn: Stored
  setups: Setup[]
  model: string
  step?: Step // set while the reply is being made
  error?: string
  retry?: () => void
  ask?: (message: string) => void // send a new message; left out while one is being replied to
  changed: () => void
}) {
  const chat = turn.chat
  const answer = turn.answers.find((a) => a.setup === chat?.setup && a.model === chat?.model)
  const finished = chat?.insights !== undefined
  const worthDrawing = answer?.status === 'ok' && answer.rows.some((row) => row.some((cell) => cell !== null))
  const seconds = useElapsed(!!step)
  const [reading, setReading] = useState('')
  const [readingError, setReadingError] = useState('')
  const answered = turn.readings ?? []
  // Only beside a result: a reading of nothing found would find nothing either.
  const readings = finished && worthDrawing && chat?.question
    ? otherReadings(answer, [turn.question, chat.question]).filter((r) => !answered.some((a) => a.reading === r))
    : []

  async function readAgain(chosen: string) {
    setReading(chosen)
    setReadingError('')
    try {
      await api.readAgain(turn.id, chosen)
      changed()
    } catch (reason) {
      setReadingError((reason as Error).message)
    }
    setReading('')
  }

  return (
    <section className="turn">
      <div className="question">{turn.question}</div>
      <div className="reply" aria-live="polite">
        <span className="brand-mark" aria-hidden="true">
          <Plane />
        </span>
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
          {step && (
            <div className="muted working">
              {STEPS[step]}
              {seconds > 0 && <span className="small"> {seconds} s</span>}
            </div>
          )}
          {worthDrawing && (
            <div className="card">
              <Result answer={answer} />
              {answer.truncated && <div className="badge warn">Truncated at the row limit</div>}
            </div>
          )}
          {answer && <Gaps answer={answer} />}
          {chat?.note && <div className="notice info">{chat.note}</div>}
          {answer &&
            answered.map((other) => <TwoReadings key={other.reading} main={answer} other={other} />)}
          {readings.length > 0 && (
            <div className="readings" aria-label="Other ways to read this">
              <span className="muted small">
                {reading ? `Answering with “${reading}”…` : 'Other ways to read this:'}
              </span>
              {readings.map((offered) => (
                <button
                  key={offered}
                  disabled={!ask || !!reading}
                  title="Ask again with this reading"
                  onClick={() => void readAgain(offered)}
                >
                  {offered}
                </button>
              ))}
            </div>
          )}
          {readingError && <div className="notice bad">{readingError}</div>}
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
          {finished && chat && !step && <Thumbs turn={turn} chat={chat} />}
          {answer && !step && <Workings turn={turn} answer={answer} setup={setups.find((s) => s.id === answer.setup)} />}
          {answer && !step && <Compare turn={turn} setups={setups} model={model} changed={changed} />}
        </div>
      </div>
    </section>
  )
}
