"use client";

import { create } from "zustand";

import { RealtimeVoice, type VoiceState } from "@/lib/realtime";
import {
  ApiError,
  getSession,
  streamChat,
  type AgentEvent,
  type AgentEventOf,
  type ChaosConfig,
  type ChatRequest,
  type ConfidenceReport,
  type ProposedAction,
  type SessionView,
  type Ticket,
} from "@/lib/api";

// ───────────────────────── view model ─────────────────────────

export type StepStatus = "running" | "ok" | "error" | "retrying" | "skipped";

export interface Step {
  id: string;
  kind: "node" | "tool" | "llm";
  name: string;
  label: string;
  status: StepStatus;
  durationMs?: number;
  summary?: string;
  attempt?: number;
}

export type TurnPhase =
  | "thinking"
  | "streaming"
  | "verifying"
  | "awaiting_confirmation"
  | "final"
  | "error";

export interface CitationInfo {
  chunkId: string;
  docTitle: string;
  sectionPath: string;
  similarity: number;
}

export interface Usage {
  llmCalls: number;
  inputTokens: number;
  outputTokens: number;
  costUsd: number;
  firstTokenMs?: number;
  fallbackUsed: boolean;
}

export interface AssistantTurn {
  id: string;
  phase: TurnPhase;
  content: string;
  draftWithheld: boolean; // guardrail rejected the streamed draft
  replacedDraft: boolean;
  steps: Step[];
  citations: Record<string, CitationInfo>;
  confidence?: ConfidenceReport;
  action?: ProposedAction & { state: "pending" | "approved" | "declined" };
  escalation?: { ticket: Ticket; reason: string };
  error?: { code: string; message: string; retryable: boolean; retryAt?: number };
  usage: Usage;
  traceId?: string;
  totalMs?: number;
  lastRequest?: Omit<ChatRequest, "session_id">; // re-sent when the server never accepted it
  startedAt: number;
  endedAt?: number;
  restored?: boolean;
  modality?: "text" | "voice";
  interrupted?: boolean;
}

export type ChatItem =
  | { kind: "user"; id: string; text: string; modality?: "text" | "voice"; pending?: boolean }
  | { kind: "assistant"; turn: AssistantTurn };

export interface VoiceSlice {
  active: boolean;
  state: VoiceState;
  startedAt?: number;
  muted: boolean;
  error?: string;
  lastLatencyMs?: number;
  costUsd: number;
  client?: RealtimeVoice;
}

interface ChatState {
  sessionId: string;
  mode: "chat" | "voice";
  voice: VoiceSlice;
  startVoice: () => Promise<void>;
  stopVoice: () => Promise<void>;
  toggleMute: () => void;
  setMode: (mode: "chat" | "voice") => void;
  items: ChatItem[];
  busy: boolean;
  session?: SessionView;
  chaos: ChaosConfig | null;
  traceVersion: number; // bumped whenever a new trace is saved → drawer refetches
  bumpTraces: () => void;
  init: () => Promise<void>;
  send: (text: string) => Promise<void>;
  confirm: (approved: boolean) => Promise<void>;
  retry: () => Promise<void>;
  newSession: () => void;
  setChaos: (chaos: ChaosConfig | null) => void;
}

// ───────────────────────── helpers ─────────────────────────

const SESSION_KEY = "lumora.session";
const uid = () => crypto.randomUUID().replaceAll("-", "");

function newTurn(): AssistantTurn {
  return {
    id: uid(),
    phase: "thinking",
    content: "",
    draftWithheld: false,
    replacedDraft: false,
    steps: [],
    citations: {},
    usage: { llmCalls: 0, inputTokens: 0, outputTokens: 0, costUsd: 0, fallbackUsed: false },
    startedAt: Date.now(),
  };
}

/** Pure reducer: fold one wire event into a turn. Exhaustive over the event union. */
export function applyEvent(turn: AssistantTurn, ev: AgentEvent): AssistantTurn {
  const t: AssistantTurn = { ...turn };
  switch (ev.type) {
    case "step_start": {
      t.steps = [...t.steps, { id: ev.step_id, kind: ev.kind, name: ev.name, label: ev.label, status: "running" }];
      if (ev.name === "grounding") t.phase = "verifying";
      // Text before a tool call is a preamble, not the answer.
      if (ev.kind === "tool" && t.phase === "streaming") t.content = "";
      return t;
    }
    case "step_end": {
      t.steps = t.steps.map((s) =>
        s.id === ev.step_id
          ? { ...s, status: ev.status, durationMs: ev.duration_ms, summary: ev.summary, attempt: ev.attempt }
          : s,
      );
      return t;
    }
    case "token": {
      if (t.draftWithheld) {
        t.content = "";
        t.draftWithheld = false;
      }
      t.content += ev.delta;
      t.phase = "streaming";
      return t;
    }
    case "llm_usage": {
      t.usage = {
        llmCalls: t.usage.llmCalls + 1,
        inputTokens: t.usage.inputTokens + ev.input_tokens,
        outputTokens: t.usage.outputTokens + ev.output_tokens,
        costUsd: t.usage.costUsd + ev.cost_usd,
        firstTokenMs:
          t.usage.firstTokenMs ?? (ev.purpose === "agent" && ev.ttft_ms != null ? ev.ttft_ms : undefined),
        fallbackUsed: t.usage.fallbackUsed || ev.fallback,
      };
      return t;
    }
    case "citation": {
      t.citations = {
        ...t.citations,
        [ev.chunk_id]: {
          chunkId: ev.chunk_id,
          docTitle: ev.doc_title,
          sectionPath: ev.section_path,
          similarity: ev.similarity,
        },
      };
      return t;
    }
    case "confidence": {
      t.confidence = ev.report;
      if (ev.report.decision === "escalate" && t.content) t.draftWithheld = true;
      return t;
    }
    case "action_proposed":
    case "awaiting_confirmation": {
      t.action = { ...ev.action, state: "pending" };
      if (ev.type === "awaiting_confirmation") t.phase = "awaiting_confirmation";
      return t;
    }
    case "escalation":
      t.escalation = { ticket: ev.ticket, reason: ev.reason };
      return t;
    case "final":
      t.content = ev.content;
      t.replacedDraft = ev.replaced_draft;
      t.draftWithheld = false;
      t.phase = "final";
      return t;
    case "error":
      t.error = { code: ev.code, message: ev.message, retryable: ev.retryable };
      t.phase = "error";
      return t;
    case "trace":
      t.traceId = ev.trace_id;
      // Server-measured processing time, summed across runs of the same turn (e.g. a failed
      // attempt + retry, or proposal + confirmation) — excludes time the user spent reading.
      t.totalMs = (t.totalMs ?? 0) + ev.duration_ms;
      if (ev.ttft_ms != null) t.usage = { ...t.usage, firstTokenMs: ev.ttft_ms };
      return t;
    case "done":
      if (t.phase !== "awaiting_confirmation" && t.phase !== "error") t.phase = "final";
      t.endedAt = Date.now();
      return t;
    default: {
      const _exhaustive: never = ev;
      return _exhaustive;
    }
  }
}

function restoredItems(view: SessionView): ChatItem[] {
  const items: ChatItem[] = [];
  view.messages.forEach((m) => {
    if (m.role === "user") items.push({ kind: "user", id: uid(), text: m.content });
    else items.push({ kind: "assistant", turn: { ...newTurn(), phase: "final", content: m.content, restored: true } });
  });
  if (view.pending_action) {
    const last = items.findLast((i) => i.kind === "assistant") as Extract<ChatItem, { kind: "assistant" }> | undefined;
    const turn = { ...newTurn(), phase: "awaiting_confirmation" as const, restored: true,
      action: { ...view.pending_action, state: "pending" as const } };
    if (!last || items.at(-1)?.kind === "user") items.push({ kind: "assistant", turn });
    else last.turn = { ...last.turn, ...turn, content: last.turn.content };
  }
  return items;
}

// ───────────────────────── store ─────────────────────────

export const useChat = create<ChatState>((set, get) => {
  const updateTurn = (turnId: string, fn: (t: AssistantTurn) => AssistantTurn) =>
    set((s) => ({
      items: s.items.map((i) => (i.kind === "assistant" && i.turn.id === turnId ? { ...i, turn: fn(i.turn) } : i)),
    }));

  const lastTurn = (): AssistantTurn | undefined =>
    (get().items.findLast((i) => i.kind === "assistant") as Extract<ChatItem, { kind: "assistant" }> | undefined)?.turn;

  const refreshSession = async () => {
    try {
      set({ session: await getSession(get().sessionId) });
    } catch {
      /* non-critical: header badge only */
    }
  };

  const run = async (turnId: string, req: Omit<ChatRequest, "session_id">) => {
    set({ busy: true });
    if (!req.retry) updateTurn(turnId, (t) => ({ ...t, lastRequest: req }));
    try {
      for await (const ev of streamChat({ session_id: get().sessionId, ...req }, { chaos: get().chaos })) {
        updateTurn(turnId, (t) => applyEvent(t, ev));
        if (ev.type === "trace") get().bumpTraces();
      }
    } catch (err) {
      const e =
        err instanceof ApiError
          ? {
              code: err.code,
              message: err.message,
              retryable: err.code !== "budget_exceeded" && err.code !== "daily_budget_exceeded",
              retryAt: err.retryAfterS ? Date.now() + err.retryAfterS * 1000 : undefined,
            }
          : { code: "network", message: "Connection lost. Your conversation is saved — retry to continue.", retryable: true };
      updateTurn(turnId, (t) => ({ ...t, phase: "error", error: e, endedAt: Date.now() }));
    } finally {
      set({ busy: false });
      void refreshSession();
    }
  };

  // ── voice: map Realtime callbacks onto the same chat items as text turns ──
  let voiceTurnId: string | undefined; // one assistant turn per user utterance

  const ensureVoiceTurn = (): string => {
    if (voiceTurnId) return voiceTurnId;
    const turn: AssistantTurn = { ...newTurn(), modality: "voice" };
    voiceTurnId = turn.id;
    set((s) => ({ items: [...s.items, { kind: "assistant", turn }] }));
    return turn.id;
  };

  const setVoice = (patch: Partial<VoiceSlice>) => set((s) => ({ voice: { ...s.voice, ...patch } }));

  return {
    sessionId: "",
    mode: "chat",
    voice: { active: false, state: "idle", muted: false, costUsd: 0 },
    items: [],
    busy: false,
    chaos: null,
    traceVersion: 0,
    bumpTraces: () => set((s) => ({ traceVersion: s.traceVersion + 1 })),

    init: async () => {
      let id = localStorage.getItem(SESSION_KEY);
      if (!id) {
        id = uid();
        localStorage.setItem(SESSION_KEY, id);
      }
      set({ sessionId: id });
      try {
        const view = await getSession(id);
        set({ session: view, items: restoredItems(view) });
      } catch {
        /* fresh session or API down — the first send will surface errors */
      }
    },

    send: async (text) => {
      const trimmed = text.trim();
      if (!trimmed || get().busy) return;
      const turn = newTurn();
      set((s) => ({ items: [...s.items, { kind: "user", id: uid(), text: trimmed }, { kind: "assistant", turn }] }));
      await run(turn.id, { message: trimmed, modality: "text" });
    },

    confirm: async (approved) => {
      const voiceClient = get().voice.client;
      if (voiceClient && get().voice.active) {
        const turn = lastTurn();
        if (turn?.action)
          updateTurn(turn.id, (t) => ({ ...t, action: t.action && { ...t.action, state: approved ? "approved" : "declined" } }));
        voiceClient.sendText(approved ? "Yes, please go ahead." : "No, please cancel that.");
        return;
      }
      const turn = lastTurn();
      if (!turn?.action || get().busy) return;
      updateTurn(turn.id, (t) => ({
        ...t,
        phase: "thinking",
        action: t.action && { ...t.action, state: approved ? "approved" : "declined" },
      }));
      await run(turn.id, { confirm: approved });
    },

    retry: async () => {
      const turn = lastTurn();
      if (!turn || get().busy) return;
      // Resume from the checkpoint if the turn started server-side; otherwise (429, 409,
      // network error before acceptance) re-send the original request.
      let resumable = false;
      try {
        resumable = (await getSession(get().sessionId)).can_retry;
      } catch {
        /* fall through to re-send */
      }
      updateTurn(turn.id, (t) => ({ ...t, phase: "thinking", error: undefined }));
      await run(turn.id, resumable || !turn.lastRequest ? { retry: true } : turn.lastRequest);
    },

    newSession: () => {
      if (get().voice.active) return;
      const id = uid();
      localStorage.setItem(SESSION_KEY, id);
      set({ sessionId: id, items: [], session: undefined });
    },

    setChaos: (chaos) => set({ chaos }),

    setMode: (mode) => set({ mode }),

    toggleMute: () => {
      const v = get().voice;
      v.client?.setMuted(!v.muted);
      setVoice({ muted: !v.muted });
    },

    startVoice: async () => {
      if (get().voice.active || get().busy) return;
      voiceTurnId = undefined;
      const client = new RealtimeVoice(
        get().sessionId,
        {
          onState: (state) => setVoice({ state }),
          onUserSpeechStart: (itemId) => {
            voiceTurnId = undefined; // next assistant output starts a new turn
            set((s) => ({ items: [...s.items, { kind: "user", id: itemId, text: "", modality: "voice", pending: true }] }));
          },
          onUserTranscript: (itemId, text, final) =>
            set((s) => ({
              items: s.items.map((i) =>
                i.kind === "user" && i.id === itemId
                  ? { ...i, text: final ? text || "(inaudible)" : i.text + text, pending: !final }
                  : i,
              ),
            })),
          onAssistantStart: () => {
            ensureVoiceTurn();
          },
          onAssistantDelta: (_, delta) => {
            const id = ensureVoiceTurn();
            updateTurn(id, (t) => applyEvent(t, { type: "token", delta, ts: Date.now() / 1000 }));
          },
          onAssistantDone: (_, interrupted) => {
            const id = ensureVoiceTurn();
            updateTurn(id, (t) => ({
              ...t,
              phase: t.action?.state === "pending" ? "awaiting_confirmation" : "final",
              interrupted: t.interrupted || interrupted,
              endedAt: Date.now(),
            }));
          },
          onToolEvents: (events) => {
            const id = ensureVoiceTurn();
            updateTurn(id, (t) => events.reduce(applyEvent, t));
          },
          onUsage: ({ costUsd, inputTokens, outputTokens, latencyMs }) => {
            if (latencyMs != null) setVoice({ lastLatencyMs: latencyMs });
            if (costUsd || inputTokens) {
              get().bumpTraces();
              setVoice({ costUsd: get().voice.costUsd + costUsd });
              const id = voiceTurnId;
              if (id)
                updateTurn(id, (t) => ({
                  ...t,
                  usage: {
                    ...t.usage,
                    llmCalls: t.usage.llmCalls + 1,
                    inputTokens: t.usage.inputTokens + inputTokens,
                    outputTokens: t.usage.outputTokens + outputTokens,
                    costUsd: t.usage.costUsd + costUsd,
                  },
                }));
            }
          },
          onError: (message, fatal) => setVoice(fatal ? { error: message, state: "error" } : { error: message }),
          onEnded: (reason) => {
            set((s) => ({ voice: { ...s.voice, active: false, client: undefined, state: "idle" }, mode: "chat" }));
            if (reason === "max_duration")
              setVoice({ error: "Voice calls are limited to 5 minutes in this demo — continue here in chat." });
            void refreshSession();
          },
        },
        () => get().chaos,
      );
      set({ mode: "voice" });
      setVoice({ active: true, client, error: undefined, startedAt: Date.now(), muted: false, costUsd: 0 });
      try {
        await client.start();
      } catch (err) {
        const message = err instanceof ApiError ? err.message : "Couldn't start voice. You can continue in chat.";
        await client.stop("failed");
        setVoice({ error: message, state: "error" });
      }
    },

    stopVoice: async () => {
      await get().voice.client?.stop("user");
    },
  };
});

export type { AgentEventOf };
