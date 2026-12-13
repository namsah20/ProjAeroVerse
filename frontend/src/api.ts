export type Setup = { id: string; label: string; about: string }

export type Status = {
  run: string
  setups: Setup[]
  models: string[]
  spent_usd: number
  budget_usd: number
  key_present: boolean
  max_question_chars: number
  suggestions: string[]
  chat: { setup: string; model: string }
  years?: number[] // the years the data holds, in order
  months?: [number, number][] // the months the data holds, as [year, month], in order
  notice?: string[] // what visitors of an online demo should know, one point each
}

export type Entry = {
  kind: string
  name: string
  description: string
  sql: string
  synonyms: string[]
  alternatives: string[]
  null_handling: string
  always: boolean
  source: string
}

export type Cell = string | number | boolean | null

export type Measure = { name: string; percent: boolean; values: Cell[] }

export type Chart =
  | { kind: 'tiles'; tiles: { label: string; value: Cell; percent: boolean }[] }
  | { kind: 'parts'; categories: string[]; series: { name: string; values: number[] }[] }
  | { kind: 'bar' | 'line'; label: string; categories: string[]; clipped: boolean; measures: Measure[] }

export type Answer = {
  question: string
  setup: string
  model: string
  status: 'ok' | 'bad_sql' | 'malformed' | 'refused'
  sql: string
  reading: string
  refusal: string
  error: string
  attempts: number
  columns: string[]
  rows: Cell[][]
  truncated: boolean
  context_tokens: number
  entries: Entry[]
  input_tokens: number
  output_tokens: number
  cost_usd: number
  cached: boolean
  total_seconds: number
  chart: Chart | null
  notes?: string[] // time the question asks for that the data does not fully hold
  widened_from?: string // the model's own query, when the chat ran it again with the figure
}

/** `updated` is when the conversation was last used, as an ISO time in UTC. */
export type ConversationRow = { id: number; title: string; saved: boolean; updated?: string }
/** The assistant's side of a turn. Only a finished one has `insights` and the rest. */
export type Reply = {
  kind: 'data' | 'talk'
  setup: string
  model: string
  question: string
  rewritten: boolean
  text: string
  insights?: string[]
  followups?: string[]
  note?: string
  cost_usd?: number
}
/** The chat's question answered again under another reading of its terms. */
export type Reading = { reading: string; answer: Answer }
export type Feedback = { verdict: 'up' | 'down'; note: string }
export type Turn = {
  id: number
  question: string
  chat: Reply | null
  answers: Answer[]
  readings?: Reading[]
  feedback?: Feedback | null
}
export type Conversation = ConversationRow & { turns: Turn[] }

export type Layer = { setup: string; title: string; directory: string; entries: Entry[] }

/** One month of flights as the load handled it. */
export type MonthLoad = { year: number; month: number; read: number; loaded: number; quarantined: number; warnings: number }
/** Shares of cells that agree exactly with the published delay-cause aggregates, per measure. */
export type Crosscheck = {
  source: string
  measures: string[]
  years: { year: number; months: number; cells: number; exact: number[] }[]
  cells: number
  exact: number[]
}

export type Quality = {
  groups: { name: string; files: number; rows_in: number; quarantined: number; passed: number }[]
  months?: MonthLoad[]
  crosscheck?: Crosscheck | null
  errors: Record<string, number>
  warnings: Record<string, number>
  contracts: { name: string; columns: number; rules: { name: string; severity: string; check: string }[] }[]
}

type Row = Record<string, string | number | null>

export type Run = { name: string; about: string }

export type Evaluation = {
  run: string
  about: string
  runs: Run[]
  commit: string
  answers: number
  questions: number
  repeats: number
  models: string[]
  accuracy: Row[]
  comparisons: Row[]
  categories: Row[]
  ambiguity: Row[]
  failures: Row[]
  ablation: Row[] // setup C with the curated layer minus one part at a time; empty if not run
  ablation_model: string | null
}

export type QuestionRow = {
  id: string
  category: string
  question: string
  scores: Record<string, Record<string, number>>
}

export type QuestionDetail = {
  id: string
  question: string
  reference_sql: string
  model: string
  answers: {
    setup: string
    repeat: number
    status: string
    execution_match: boolean
    sql: string
    reading: string
    error: string
  }[]
}

export type Step = 'understanding' | 'querying' | 'writing'

export type ChatEvent =
  | { type: 'started'; conversation_id: number; turn_id: number }
  | { type: 'step'; step: Step }
  | { type: 'understood'; question: string; rewritten: boolean }
  | { type: 'answer'; answer: Answer }
  | { type: 'reply'; chat: Reply }
  | { type: 'error'; error: string }
  | { type: 'done' }

export type Message = {
  message?: string
  conversation_id?: number | null
  turn_id?: number
  setup: string
  model: string
}

async function request(path: string, method = 'GET', body?: unknown, signal?: AbortSignal) {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      signal,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (reason) {
    if (signal?.aborted) throw reason
    throw new Error('Cannot reach the AeroVerse server. Start it with `make web`.')
  }
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(data?.error ?? `The server answered ${response.status}.`)
  }
  return response
}

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  const response = await request(path, method, body)
  return (await response.json()) as T
}

/** Send a message and hand on each step of the reply as it arrives. */
async function chat(sent: Message, receive: (event: ChatEvent) => void, signal: AbortSignal) {
  const response = await request('/chat', 'POST', sent, signal)
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader()
  let waiting = ''
  let finished = false
  for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    const parts = (waiting + value).split('\n\n')
    waiting = parts.pop() ?? ''
    for (const part of parts) {
      if (!part.startsWith('data: ')) continue
      const event = JSON.parse(part.slice(6)) as ChatEvent
      finished = finished || event.type === 'done'
      receive(event)
    }
  }
  if (!finished) throw new Error('The reply was cut off. Is the server still running?')
}

/** The run to show, as a query parameter; none means the main run. */
const ofRun = (run: string, joiner: '?' | '&') => (run ? `${joiner}run=${encodeURIComponent(run)}` : '')

export const api = {
  status: () => call<Status>('/status'),
  conversations: () => call<ConversationRow[]>('/conversations'),
  conversation: (id: number) => call<Conversation>(`/conversations/${id}`),
  update: (id: number, change: { title?: string; saved?: boolean }) =>
    call(`/conversations/${id}`, 'PATCH', change),
  remove: (id: number) => call(`/conversations/${id}`, 'DELETE'),
  chat,
  answer: (turnId: number, setup: string, model: string, refusal: boolean) =>
    call<Answer>(`/turns/${turnId}/answers`, 'POST', { setup, model, refusal }),
  readAgain: (turnId: number, reading: string) => call<Reading>(`/turns/${turnId}/readings`, 'POST', { reading }),
  feedback: (turnId: number, verdict: Feedback['verdict'] | null, note = '') =>
    call(`/turns/${turnId}/feedback`, 'PUT', { verdict, note }),
  layers: () => call<Layer[]>('/layers'),
  quality: () => call<Quality>('/quality'),
  evaluation: (run = '') => call<Evaluation>(`/evaluation${ofRun(run, '?')}`),
  questions: (run = '') => call<QuestionRow[]>(`/evaluation/questions${ofRun(run, '?')}`),
  question: (id: string, model: string, run = '') =>
    call<QuestionDetail>(`/evaluation/questions/${id}?model=${encodeURIComponent(model)}${ofRun(run, '&')}`),
}
