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
}

export type ConversationRow = { id: number; title: string; saved: boolean }
export type Turn = { id: number; question: string; answers: Answer[] }
export type Conversation = ConversationRow & { turns: Turn[] }

export type Layer = { setup: string; title: string; directory: string; entries: Entry[] }

export type Quality = {
  groups: { name: string; files: number; rows_in: number; quarantined: number; passed: number }[]
  errors: Record<string, number>
  warnings: Record<string, number>
  contracts: { name: string; columns: number; rules: { name: string; severity: string; check: string }[] }[]
}

type Row = Record<string, string | number | null>

export type Evaluation = {
  run: string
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

async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new Error('Cannot reach the AeroVerse server. Start it with `make web`.')
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) throw new Error(data?.error ?? `The server answered ${response.status}.`)
  return data as T
}

export const api = {
  status: () => call<Status>('/status'),
  conversations: () => call<ConversationRow[]>('/conversations'),
  conversation: (id: number) => call<Conversation>(`/conversations/${id}`),
  update: (id: number, change: { title?: string; saved?: boolean }) =>
    call(`/conversations/${id}`, 'PATCH', change),
  remove: (id: number) => call(`/conversations/${id}`, 'DELETE'),
  addTurn: (question: string, conversationId: number | null) =>
    call<{ conversation_id: number; turn_id: number; question: string }>('/turns', 'POST', {
      question,
      conversation_id: conversationId,
    }),
  answer: (turnId: number, setup: string, model: string, refusal: boolean) =>
    call<Answer>(`/turns/${turnId}/answers`, 'POST', { setup, model, refusal }),
  layers: () => call<Layer[]>('/layers'),
  quality: () => call<Quality>('/quality'),
  evaluation: () => call<Evaluation>('/evaluation'),
  questions: () => call<QuestionRow[]>('/evaluation/questions'),
  question: (id: string, model: string) =>
    call<QuestionDetail>(`/evaluation/questions/${id}?model=${encodeURIComponent(model)}`),
}
