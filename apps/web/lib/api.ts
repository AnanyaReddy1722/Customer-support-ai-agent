import type {
  ChaosConfig,
  ChatRequest,
  Metrics,
  SpanView,
  TraceDetail,
  TraceSummary,
  ConfidenceReport,
  ProposedAction,
  SessionView,
  Ticket,
  VoiceSessionResponse,
  VoiceToolResult,
  VoiceUsageResponse,
  WireContract,
} from "./generated/api";

export type {
  ChaosConfig,
  ChatRequest,
  Metrics,
  SpanView,
  TraceDetail,
  TraceSummary,
  ConfidenceReport,
  ProposedAction,
  SessionView,
  Ticket,
  VoiceSessionResponse,
  VoiceToolResult,
  VoiceUsageResponse,
};
export type AgentEvent = WireContract["event"];
export type AgentEventOf<T extends AgentEvent["type"]> = Extract<AgentEvent, { type: T }>;

export const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryAfterS?: number,
  ) {
    super(message);
  }
}

async function toApiError(res: Response): Promise<ApiError> {
  let detail: unknown = null;
  try {
    detail = (await res.json())?.detail;
  } catch {
    /* non-JSON body */
  }
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { code?: string; message: string; retry_after_s?: number };
    return new ApiError(res.status, d.code ?? `http_${res.status}`, d.message, d.retry_after_s);
  }
  const fallback =
    res.status === 429
      ? "You're sending messages too quickly. Please wait a moment."
      : res.status >= 500
        ? "The support service is temporarily unavailable."
        : `Request failed (${res.status}).`;
  return new ApiError(res.status, `http_${res.status}`, typeof detail === "string" ? detail : fallback);
}

/** Parse a `text/event-stream` body into JSON `data:` payloads. */
async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<unknown> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sep: number;
    while ((sep = buffer.search(/\r?\n\r?\n/)) !== -1) {
      const frame = buffer.slice(0, sep);
      buffer = buffer.slice(sep).replace(/^\r?\n\r?\n/, "");
      const data = frame
        .split(/\r?\n/)
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trimStart())
        .join("\n");
      if (data) yield JSON.parse(data);
    }
  }
}

export interface StreamOptions {
  signal?: AbortSignal;
  chaos?: ChaosConfig | null;
}

export async function* streamChat(
  req: ChatRequest,
  { signal, chaos }: StreamOptions = {},
): AsyncGenerator<AgentEvent> {
  const res = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      ...(chaos ? { "x-chaos": JSON.stringify(chaos) } : {}),
    },
    body: JSON.stringify(req),
    signal,
  });
  if (!res.ok || !res.body) throw await toApiError(res);
  for await (const event of readSse(res.body)) yield event as AgentEvent;
}

export async function getSession(sessionId: string): Promise<SessionView> {
  const res = await fetch(`${API_BASE}/api/sessions/${encodeURIComponent(sessionId)}`, {
    cache: "no-store",
  });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as SessionView;
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, { cache: "no-store" });
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as T;
}

export const getTraces = (sessionId: string) =>
  getJson<TraceSummary[]>(`/api/sessions/${encodeURIComponent(sessionId)}/traces?limit=50`);
export const getTrace = (traceId: string) => getJson<TraceDetail>(`/api/traces/${encodeURIComponent(traceId)}`);
export const getSessionMetrics = (sessionId: string) =>
  getJson<Metrics>(`/api/sessions/${encodeURIComponent(sessionId)}/metrics`);
