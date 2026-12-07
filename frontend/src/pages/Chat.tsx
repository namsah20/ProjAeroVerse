import { useEffect, useRef, useState } from 'react'

import { api, type ChatEvent, type Conversation, type Message, type Status, type Step, type Turn as Stored } from '../api'
import Sidebar from '../components/Sidebar'
import Coverage from '../components/Coverage'
import Turn from '../components/Turn'
import { ArrowUp, Chevron, Star } from '../components/icons'
import { yearSpan } from '../format'
import { useAsync } from '../useAsync'

/** The message being replied to right now. */
type Live = { conversationId: number | null; turn: Stored; step?: Step; error?: string }

function follow(live: Live, event: ChatEvent): Live {
  const turn = live.turn
  switch (event.type) {
    case 'started':
      return { ...live, conversationId: event.conversation_id, turn: { ...turn, id: event.turn_id } }
    case 'step':
      return { ...live, step: event.step }
    case 'understood':
      return {
        ...live,
        turn: { ...turn, chat: { ...turn.chat!, kind: 'data', question: event.question, rewritten: event.rewritten } },
      }
    case 'answer':
      return { ...live, turn: { ...turn, answers: [event.answer] } }
    case 'reply':
      return { ...live, step: undefined, turn: { ...turn, chat: event.chat } }
    case 'error':
      return { ...live, step: undefined, error: event.error }
    case 'done':
      return { ...live, step: undefined }
  }
}

export default function Chat({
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
  const [live, setLive] = useState<Live | null>(null)
  const [errors, setErrors] = useState<Record<number, string>>({})
  const [error, setError] = useState('')
  const [text, setText] = useState('')
  const [chosenSetup, setSetup] = useState('')
  const [chosenModel, setModel] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const shown = useRef(conversationId)
  const stopper = useRef<AbortController | null>(null)
  const end = useRef<HTMLDivElement>(null)
  const box = useRef<HTMLTextAreaElement>(null)

  const setup = chosenSetup || status?.chat.setup || ''
  const model = chosenModel || status?.chat.model || ''
  const busy = live !== null
  const chosen = status?.setups.find((s) => s.id === setup)

  const open = (id: number) =>
    api.conversation(id).then(
      (found) => {
        if (shown.current === id) setConversation(found)
      },
      (reason: Error) => {
        if (shown.current === id) setError(reason.message)
      },
    )

  useEffect(() => {
    shown.current = conversationId
    setError('')
    setConversation((old) => (old?.id === conversationId ? old : null))
    if (conversationId !== null) void open(conversationId)
    else box.current?.focus()
  }, [conversationId])

  const here = live && live.conversationId === conversationId ? live : null
  const stored = conversationId !== null && conversation?.id === conversationId ? conversation.turns : []
  const turns = here ? [...stored.filter((t) => t.id !== here.turn.id), here.turn] : stored

  // The message box grows with what is typed, up to the height the stylesheet allows.
  useEffect(() => {
    const area = box.current
    if (!area) return
    area.style.height = 'auto'
    area.style.height = `${area.scrollHeight}px`
  }, [text])

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [turns.length, here?.step, here?.turn.answers.length])

  async function send(message: string, again?: Stored) {
    if (busy || !status || (!again && !message.trim())) return
    const controller = new AbortController()
    stopper.current = controller
    const sent: Message = again
      ? { turn_id: again.id, setup, model }
      : { message: message.trim(), conversation_id: conversationId, setup, model }
    let current: Live = {
      conversationId,
      step: 'understanding',
      turn: {
        id: again?.id ?? -1,
        question: again?.question ?? message.trim(),
        chat: { kind: 'data', setup, model, question: '', rewritten: false, text: '' },
        answers: [],
      },
    }
    setLive(current)
    setError('')
    if (again) setErrors(({ [again.id]: _, ...rest }) => rest)
    else setText('')
    try {
      await api.chat(
        sent,
        (event) => {
          current = follow(current, event)
          setLive(current)
          if (event.type === 'started') {
            shown.current = event.conversation_id
            window.location.hash = `#/c/${event.conversation_id}`
            list.reload()
          }
        },
        controller.signal,
      )
    } catch (reason) {
      if (!controller.signal.aborted) {
        const said = (reason as Error).message
        if (current.turn.id === -1) {
          setError(said)
          setText(message)
        } else current = { ...current, error: said }
      }
    }
    if (current.error) setErrors((all) => ({ ...all, [current.turn.id]: current.error! }))
    if (current.conversationId !== null && shown.current === current.conversationId) await open(current.conversationId)
    setLive(null)
    list.reload()
    onSpent()
  }

  const last = turns[turns.length - 1]
  const row = list.data?.find((r) => r.id === conversationId)
  const offered = last?.chat?.followups?.length ? last.chat.followups : last?.chat?.insights ? status?.suggestions : []

  return (
    <div className="ask">
      <Sidebar rows={list.data ?? []} current={conversationId} changed={list.reload} />
      <main className="thread">
        {row && (
          <div className="thread-head">
            <strong>{row.title}</strong>
            <button
              className="small"
              aria-pressed={row.saved}
              onClick={() => api.update(row.id, { saved: !row.saved }).then(list.reload)}
            >
              <Star filled={row.saved} /> {row.saved ? 'Saved' : 'Save'}
            </button>
          </div>
        )}
        <div className="thread-scroll">
          {turns.length === 0 && conversationId === null && (
            <div className="empty">
              <h1>Talk to the flight data</h1>
              <p className="muted">
                Every US domestic flight the airlines reported{status?.years?.length ? ` in ${yearSpan(status.years)}` : ''}.
                Ask about delays, cancellations, airlines and airports, then keep going: “and in 2008?”, “which
                airport was worst?”, “why?”
              </p>
              {!!status?.months?.length && <Coverage months={status.months} />}
              <div className="suggestions">
                {status?.suggestions.map((s) => (
                  <button key={s} disabled={busy} onClick={() => send(s)}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {turns.map((turn) => {
            const replying = here?.turn.id === turn.id
            return (
              <Turn
                key={turn.id}
                turn={turn}
                setups={status?.setups ?? []}
                model={model}
                step={replying ? here.step : undefined}
                error={replying ? here.error : errors[turn.id]}
                retry={busy || turn !== last ? undefined : () => send('', turn)}
                ask={busy ? undefined : (message) => void send(message)}
                changed={() => {
                  if (conversationId !== null) void open(conversationId)
                  onSpent()
                }}
              />
            )
          })}
          {!busy && !!offered?.length && (
            <div className="followups" aria-label="Suggested follow-ups">
              {offered.map((s) => (
                <button key={s} onClick={() => send(s)}>
                  {s}
                </button>
              ))}
            </div>
          )}
          {error && (
            <div className="notice bad" role="alert">
              {error}
            </div>
          )}
          <div ref={end} />
        </div>

        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault()
            void send(text)
          }}
        >
          <div className="input-row">
            <textarea
              ref={box}
              aria-label="Message"
              rows={1}
              placeholder={turns.length ? 'Ask a follow-up…' : 'Ask about US flights…'}
              maxLength={status?.max_question_chars}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  void send(text)
                }
                if (event.key === 'ArrowUp' && !text && last) {
                  event.preventDefault()
                  setText(last.question)
                }
              }}
            />
            {busy ? (
              <button type="button" className="stop" onClick={() => stopper.current?.abort()}>
                Stop
              </button>
            ) : (
              <button className="primary send" aria-label="Send" title="Send" disabled={!text.trim() || !status}>
                <ArrowUp />
              </button>
            )}
          </div>
          <div className="options">
            <button
              type="button"
              className="settings-toggle"
              aria-expanded={settingsOpen}
              aria-controls="experiment-settings"
              onClick={() => setSettingsOpen(!settingsOpen)}
            >
              <Chevron /> Experiment settings
              <span className="muted">
                {' '}
                · {setup}: {chosen?.label ?? '…'} · {model}
              </span>
            </button>
            <span className="hint">
              <kbd>Enter</kbd> to send · <kbd>Shift</kbd> + <kbd>Enter</kbd> for a new line · <kbd>↑</kbd> for
              the last question · figures come from a query on the data
            </span>
          </div>
          {settingsOpen && (
            <div className="options settings" id="experiment-settings">
              <label>
                Context
                <select value={setup} onChange={(e) => setSetup(e.target.value)}>
                  {status?.setups.map((s) => (
                    <option key={s.id} value={s.id} title={s.about}>
                      {s.id}: {s.label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Model
                <select value={model} onChange={(e) => setModel(e.target.value)}>
                  {status?.models.map((m) => <option key={m}>{m}</option>)}
                </select>
              </label>
              <span className="muted grow">
                {chosen?.about} The experiment compares these setups; the chat starts with {status?.chat.setup}.
              </span>
            </div>
          )}
        </form>
      </main>
    </div>
  )
}
