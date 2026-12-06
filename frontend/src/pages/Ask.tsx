import { useEffect, useRef, useState } from 'react'

import { api, type Conversation, type Status } from '../api'
import AnswerCard from '../components/AnswerCard'
import Sidebar from '../components/Sidebar'
import { useAsync } from '../useAsync'

/** A setup still being asked, or one whose call failed. */
type Pending = { turnId: number; setup: string; model: string; refusal: boolean; error: string }

export default function Ask({
  status,
  conversationId,
  onSpent,
}: {
  status: Status | null
  conversationId: number | null
  onSpent: () => void
}) {
  const list = useAsync(api.conversations, 'conversations')
  const [conversation, setConversation] = useState<Conversation | null>(null)
  const [error, setError] = useState('')
  const [pending, setPending] = useState<Pending[]>([])
  const [text, setText] = useState('')
  const [chosen, setChosen] = useState<string[]>(['C'])
  const [compare, setCompare] = useState(false)
  const [model, setModel] = useState('')
  const [refusal, setRefusal] = useState(false)
  const [sending, setSending] = useState(false)
  const shown = useRef(conversationId)
  const end = useRef<HTMLDivElement>(null)

  const open = (id: number) =>
    api.conversation(id).then(
      (found) => shown.current === id && setConversation(found),
      (reason: Error) => shown.current === id && setError(reason.message),
    )

  useEffect(() => {
    shown.current = conversationId
    setError('')
    setConversation((old) => (old?.id === conversationId ? old : null))
    if (conversationId !== null) open(conversationId)
  }, [conversationId])

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth' })
  }, [conversation?.turns.length, pending.length])

  const modelUsed = model || status?.models[0] || ''

  async function run(job: Pending, id: number) {
    setPending((jobs) => [...jobs.filter((j) => j.turnId !== job.turnId || j.setup !== job.setup), job])
    try {
      await api.answer(job.turnId, job.setup, job.model, job.refusal)
      if (shown.current === id) await open(id)
      setPending((jobs) => jobs.filter((j) => j.turnId !== job.turnId || j.setup !== job.setup))
    } catch (reason) {
      const message = (reason as Error).message
      setPending((jobs) =>
        jobs.map((j) => (j.turnId === job.turnId && j.setup === job.setup ? { ...j, error: message } : j)),
      )
    }
    onSpent()
  }

  async function send(question: string) {
    if (!question.trim() || sending || !modelUsed) return
    setSending(true)
    setError('')
    try {
      const turn = await api.addTurn(question.trim(), conversationId)
      setText('')
      shown.current = turn.conversation_id
      await open(turn.conversation_id)
      window.location.hash = `#/c/${turn.conversation_id}`
      list.reload()
      for (const setup of chosen)
        void run({ turnId: turn.turn_id, setup, model: modelUsed, refusal, error: '' }, turn.conversation_id)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setSending(false)
    }
  }

  const toggle = (id: string) => {
    if (!compare) return setChosen([id])
    const next = chosen.includes(id) ? chosen.filter((s) => s !== id) : [...chosen, id]
    if (next.length) setChosen(status!.setups.map((s) => s.id).filter((s) => next.includes(s)))
  }

  const setupOf = (id: string) => status?.setups.find((s) => s.id === id)

  return (
    <div className="ask">
      <Sidebar rows={list.data ?? []} current={conversationId} changed={list.reload} />
      <main className="thread">
        <div className="thread-scroll">
          {conversationId === null && (
            <div className="empty">
              <h1>Ask about US flights</h1>
              <p className="muted">
                21 million flights from 2008, 2024 and 2025. Pick how much meaning the model is given, or
                compare setups side by side. Each question is answered on its own.
              </p>
              <div className="suggestions">
                {status?.suggestions.map((s) => (
                  <button key={s} onClick={() => setText(s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {error && (
            <div className="notice bad" role="alert">
              {error}
            </div>
          )}
          {conversationId !== null &&
            conversation?.turns.map((turn) => {
              const waiting = pending.filter((p) => p.turnId === turn.id)
              const done = turn.answers.filter((a) => !waiting.some((w) => w.setup === a.setup && w.model === a.model))
              return (
                <section className="turn" key={turn.id}>
                  <div className="question">{turn.question}</div>
                  <div className={done.length + waiting.length > 1 ? 'answers split' : 'answers'}>
                    {done.map((answer) => (
                      <AnswerCard key={answer.setup + answer.model} answer={answer} setup={setupOf(answer.setup)} />
                    ))}
                    {waiting.map((job) => (
                      <article className="card answer" key={job.setup} aria-live="polite">
                        <header>
                          <span className="badge setup">{job.setup}</span>
                          <strong>{setupOf(job.setup)?.label}</strong>
                        </header>
                        {job.error ? (
                          <div className="notice bad">
                            {job.error}{' '}
                            <button onClick={() => run({ ...job, error: '' }, conversation.id)}>Retry</button>
                          </div>
                        ) : (
                          <div className="muted working">Building context, asking the model, running the query…</div>
                        )}
                      </article>
                    ))}
                    {done.length + waiting.length === 0 && (
                      <div className="muted">
                        No answer was stored for this question.{' '}
                        <button
                          onClick={() =>
                            run({ turnId: turn.id, setup: chosen[0], model: modelUsed, refusal, error: '' }, conversation.id)
                          }
                        >
                          Ask now
                        </button>
                      </div>
                    )}
                  </div>
                </section>
              )
            })}
          <div ref={end} />
        </div>

        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault()
            void send(text)
          }}
        >
          <div className="options">
            <div className="chips" role="group" aria-label="Setup">
              {status?.setups.map((s) => (
                <button
                  type="button"
                  key={s.id}
                  title={s.about}
                  aria-pressed={chosen.includes(s.id)}
                  onClick={() => toggle(s.id)}
                >
                  <strong>{s.id}</strong> {s.label}
                </button>
              ))}
            </div>
            <label>
              <input
                type="checkbox"
                checked={compare}
                onChange={(e) => {
                  setCompare(e.target.checked)
                  setChosen(e.target.checked ? [...new Set(['A', ...chosen])] : [chosen[chosen.length - 1]])
                }}
              />
              Compare setups
            </label>
            <label title="Lets the model say that the data cannot answer. Off in the published experiment.">
              <input type="checkbox" checked={refusal} onChange={(e) => setRefusal(e.target.checked)} />
              Allow refusal
            </label>
            <select aria-label="Model" value={modelUsed} onChange={(e) => setModel(e.target.value)}>
              {status?.models.map((m) => <option key={m}>{m}</option>)}
            </select>
          </div>
          <div className="input-row">
            <textarea
              aria-label="Question"
              rows={2}
              placeholder="e.g. What was the on-time rate of flights from Boston in winter 2025?"
              maxLength={status?.max_question_chars}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void send(text)
                }
              }}
            />
            <button className="primary" disabled={sending || !text.trim() || !status}>
              {chosen.length > 1 ? `Ask ${chosen.length} setups` : 'Ask'}
            </button>
          </div>
        </form>
      </main>
    </div>
  )
}
