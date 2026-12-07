import { useEffect, useRef, useState } from 'react'

import { api, type ChatEvent, type Conversation, type Message, type Status, type Step, type Turn as Stored } from '../api'
import Sidebar from '../components/Sidebar'
import Turn from '../components/Turn'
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
  const offered = last?.chat?.followups?.length ? last.chat.followups : last?.chat?.insights ? status?.suggestions : []

  return (
    <div className="ask">
      <Sidebar rows={list.data ?? []} current={conversationId} changed={list.reload} />
      <main className="thread">
        <div className="thread-scroll">
          {turns.length === 0 && conversationId === null && (
            <div className="empty">
              <h1>Talk to the flight data</h1>
              <p className="muted">
                21 million US flights from 2008, 2024 and 2025. Ask about delays, cancellations, airlines and
                airports, then keep going: “and in 2008?”, “which airport was worst?”, “why?”
              </p>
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
              rows={2}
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
              <button type="button" onClick={() => stopper.current?.abort()}>
                Stop
              </button>
            ) : (
              <button className="primary" disabled={!text.trim() || !status}>
                Send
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
              <span aria-hidden="true">{settingsOpen ? '▾' : '▸'}</span> Experiment settings
              <span className="muted">
                {' '}
                · {setup}: {chosen?.label ?? '…'} · {model}
              </span>
            </button>
            <span className="muted">Figures come from a query on the data; “How I got this” shows it.</span>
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
