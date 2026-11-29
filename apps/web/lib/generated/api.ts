/* Generated from the FastAPI Pydantic models by scripts/export_schema.py + json2ts. Do not edit. */

/**
 * Root object so every type lands in one schema with shared $defs.
 */
export interface WireContract {
  event:
    | StepStart
    | StepEnd
    | Token
    | LLMUsage
    | Citation
    | ConfidenceEvent
    | ActionProposed
    | EscalationEvent
    | FinalMessage
    | AwaitingConfirmation
    | TraceSaved
    | Done
    | ErrorEvent;
  chat_request: ChatRequest;
  session_view: SessionView;
  voice_session: VoiceSessionResponse;
  voice_tool_result: VoiceToolResult;
  voice_usage: VoiceUsageResponse;
  trace_summary: TraceSummary;
  trace_detail: TraceDetail;
  metrics: Metrics;
  chaos: ChaosConfig;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "StepStart".
 */
export interface StepStart {
  ts: number;
  type: "step_start";
  step_id: string;
  kind: "node" | "tool" | "llm";
  name: string;
  label: string;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "StepEnd".
 */
export interface StepEnd {
  ts: number;
  type: "step_end";
  step_id: string;
  status: "ok" | "error" | "retrying" | "skipped";
  duration_ms: number;
  summary: string;
  attempt: number;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "Token".
 */
export interface Token {
  ts: number;
  type: "token";
  delta: string;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "LLMUsage".
 */
export interface LLMUsage {
  ts: number;
  type: "llm_usage";
  purpose: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number;
  ttft_ms: number | null;
  fallback: boolean;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "Citation".
 */
export interface Citation {
  ts: number;
  type: "citation";
  chunk_id: string;
  doc_title: string;
  section_path: string;
  similarity: number;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ConfidenceEvent".
 */
export interface ConfidenceEvent {
  ts: number;
  type: "confidence";
  report: ConfidenceReport;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ConfidenceReport".
 */
export interface ConfidenceReport {
  retrieval: number | null;
  grounding: number;
  intent: number;
  combined: number;
  decision: "answer" | "answer_with_caveat" | "escalate" | "out_of_scope";
  unsupported_claims: string[];
  explanation: string;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ActionProposed".
 */
export interface ActionProposed {
  ts: number;
  type: "action_proposed";
  action: ProposedAction;
}
/**
 * An action tool call that passed policy pre-checks and awaits user confirmation.
 *
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ProposedAction".
 */
export interface ProposedAction {
  tool_call_id: string;
  tool: string;
  args: {
    [k: string]: unknown;
  };
  summary: string;
  policy_note: string;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "EscalationEvent".
 */
export interface EscalationEvent {
  ts: number;
  type: "escalation";
  ticket: Ticket;
  reason: string;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "Ticket".
 */
export interface Ticket {
  id: string;
  category: "billing" | "refund_approval" | "contract" | "security" | "privacy" | "technical" | "other";
  priority: "low" | "normal" | "high" | "urgent";
  team: string;
  first_response_target: string;
  summary: string;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "FinalMessage".
 */
export interface FinalMessage {
  ts: number;
  type: "final";
  content: string;
  replaced_draft: boolean;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "AwaitingConfirmation".
 */
export interface AwaitingConfirmation {
  ts: number;
  type: "awaiting_confirmation";
  action: ProposedAction;
}
/**
 * End-of-turn summary; the observability drawer fetches full spans by id.
 *
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "TraceSaved".
 */
export interface TraceSaved {
  ts: number;
  type: "trace";
  trace_id: string;
  duration_ms: number;
  ttft_ms: number | null;
  cost_usd: number;
  llm_calls: number;
  tool_calls: number;
  outcome: string | null;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "Done".
 */
export interface Done {
  ts: number;
  type: "done";
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ErrorEvent".
 */
export interface ErrorEvent {
  ts: number;
  type: "error";
  code: string;
  message: string;
  retryable: boolean;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ChatRequest".
 */
export interface ChatRequest {
  session_id: string;
  message?: string | null;
  confirm?: boolean | null;
  retry?: boolean;
  modality?: "text" | "voice";
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "SessionView".
 */
export interface SessionView {
  session_id: string;
  messages: TranscriptMessage[];
  customer: CustomerContext | null;
  pending_action: ProposedAction | null;
  escalation: Ticket | null;
  can_retry: boolean;
  cost_usd: number;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "TranscriptMessage".
 */
export interface TranscriptMessage {
  role: "user" | "assistant";
  content: string;
}
/**
 * Verified identity. Only ever set by the verify_customer tool — never by the LLM.
 *
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "CustomerContext".
 */
export interface CustomerContext {
  customer_id: string;
  full_name: string;
  email: string;
  company: string | null;
  tier: "free" | "pro" | "enterprise";
  contract_status: "active" | "past_due" | "cancelled";
  billing_cycle: "monthly" | "annual" | "none";
  contract_end: string | null;
  seats: number;
  account_manager: string | null;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "VoiceSessionResponse".
 */
export interface VoiceSessionResponse {
  client_secret: string;
  expires_at: number;
  model: string;
  rtc_url: string;
  max_duration_s: number;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "VoiceToolResult".
 */
export interface VoiceToolResult {
  output: string;
  events: (
    | StepStart
    | StepEnd
    | Token
    | LLMUsage
    | Citation
    | ConfidenceEvent
    | ActionProposed
    | EscalationEvent
    | FinalMessage
    | AwaitingConfirmation
    | TraceSaved
    | Done
    | ErrorEvent
  )[];
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "VoiceUsageResponse".
 */
export interface VoiceUsageResponse {
  cost_usd: number;
  session_cost_usd: number;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "TraceSummary".
 */
export interface TraceSummary {
  id: string;
  kind: "chat_turn" | "voice_response" | "voice_tool";
  started_at: string;
  duration_ms: number;
  ttft_ms: number | null;
  llm_calls: number;
  tool_calls: number;
  tool_errors: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  fallback_used: boolean;
  outcome: string | null;
  user_message: string | null;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "TraceDetail".
 */
export interface TraceDetail {
  id: string;
  kind: "chat_turn" | "voice_response" | "voice_tool";
  started_at: string;
  duration_ms: number;
  ttft_ms: number | null;
  llm_calls: number;
  tool_calls: number;
  tool_errors: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  fallback_used: boolean;
  outcome: string | null;
  user_message: string | null;
  session_id: string;
  spans: SpanView[];
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "SpanView".
 */
export interface SpanView {
  id: string;
  parent_id: string | null;
  kind: "node" | "llm" | "tool";
  name: string;
  start_ms: number;
  duration_ms: number;
  status: "ok" | "error";
  attrs: {
    [k: string]: unknown;
  };
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "Metrics".
 */
export interface Metrics {
  scope: string;
  turns: number;
  voice_responses: number;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  ttft_p50_ms: number | null;
  ttft_p95_ms: number | null;
  voice_latency_p50_ms: number | null;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  llm_calls: number;
  tool_calls: number;
  tool_errors: number;
  fallback_turns: number;
  outcomes: {
    [k: string]: number;
  };
  by_model: ModelUsage[];
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ModelUsage".
 */
export interface ModelUsage {
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
}
/**
 * This interface was referenced by `WireContract`'s JSON-Schema
 * via the `definition` "ChaosConfig".
 */
export interface ChaosConfig {
  fail_tools?: {
    [k: string]: "once" | "always";
  };
  llm_fault?: "none" | "timeout" | "rate_limit" | "outage";
  slow_retrieval_ms?: number;
}
