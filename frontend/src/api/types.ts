// Shapes returned by the gateway. Timestamps are Unix seconds.

export type Role = 'admin' | 'team'

export interface Me {
  auth_required: boolean
  role: Role
  team_id: string | null
}

export type Tier = string

export interface ModelRef { provider: string; model: string }
export type ModelsMap = Record<Tier, { primary: ModelRef; fallbacks: ModelRef[] }>

export type CircuitState = 'closed' | 'open' | 'half_open'

export interface ProviderTarget {
  provider: string
  model: string
  tiers: string[]
  circuit: CircuitState
  consecutive_failures: number
  failure_threshold: number
  retry_in_seconds: number | null
  last_error: string | null
  simulated_outage_ends_in_seconds: number | null
}

export interface ProvidersStatus {
  providers: { name: string; reachable: boolean }[]
  targets: ProviderTarget[]
  simulation_enabled: boolean
}

export type RequestOutcome = 'success' | 'rate_limited' | 'budget_exceeded' | 'bad_request' | 'error' | 'cancelled'
export type AttemptOutcome = 'success' | 'failed' | 'skipped'

export interface Attempt {
  provider: string
  model: string
  outcome: AttemptOutcome
  duration_ms: number
  error: string | null
}

export interface RequestRecord {
  id: string
  created_at: number
  team_id: string
  tier: string
  provider: string | null
  model: string | null
  outcome: RequestOutcome
  status_code: number
  stream: boolean
  latency_ms: number | null
  first_token_ms: number | null
  input_tokens: number | null
  output_tokens: number | null
  tokens_estimated: boolean
  cost_usd: number | null
  served_by_fallback: boolean
  error: string | null
  attempts: Attempt[]
}

export interface RequestPage { items: RequestRecord[]; next_cursor: number | null }

export interface RequestFilters {
  team_id?: string
  outcome?: string
  tier?: string
  served_by_fallback?: string // 'true' | 'false'
}

export type StatsWindow = 'today' | '15m' | '1h' | '24h' | '7d' | '30d'

export interface StatsCounts {
  requests: number
  successes: number
  errors: number
  rate_limited: number
  budget_exceeded: number
  fallbacks: number
  input_tokens: number
  output_tokens: number
  cost_usd: number
  avg_latency_ms: number | null
}
export interface StatsPercentiles {
  p50_latency_ms: number | null
  p95_latency_ms: number | null
  p99_latency_ms: number | null
}
export interface Stats {
  window: StatsWindow
  bucket_seconds: number
  totals: StatsCounts & StatsPercentiles
  series: (StatsCounts & { timestamp: number })[]
  by_model: (StatsCounts & { provider?: string; model?: string; reference_cost_usd?: number })[]
  by_team: (StatsCounts & { team_id: string; reference_cost_usd?: number })[]
  /** Same tokens at a reference price, minus the real cost. An estimate, and absent on older gateways. */
  estimated_savings?: { reference_model: string; would_have_cost_usd: number; saved_usd: number }
}

export interface TeamUsage {
  spent_today_usd: number
  budget_remaining_usd: number
  budget_warning: boolean
  over_budget: boolean
  requests_available_now: number
}
export interface Team {
  team_id: string
  requests_per_minute: number
  burst_capacity: number
  daily_budget_usd: number
  usage: TeamUsage
}
export interface TeamLimits {
  requests_per_minute: number
  burst_capacity: number
  daily_budget_usd: number
}

export interface ApiKey { id: string; team_id: string; name: string; prefix: string; created_at: number }
export interface NewApiKey extends ApiKey { key: string }

export interface ChatMessage { role: 'system' | 'user' | 'assistant'; content: string }

export interface ChatParams {
  model: string
  team_id?: string
  temperature: number
  max_tokens?: number
  messages: ChatMessage[]
}

/** What the gateway reports about how a chat request was served. */
export interface ServedInfo {
  request_id: string
  requested_tier: string
  provider: string
  model: string
  served_by_fallback: boolean
}
export interface DoneInfo extends ServedInfo {
  id: string
  usage: { input_tokens: number; output_tokens: number }
  latency_ms: number
  cost_usd: number
  finish_reason: string
}
