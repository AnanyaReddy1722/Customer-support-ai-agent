/**
 * Browser side of voice mode: OpenAI Realtime over WebRTC.
 *
 * Audio flows browser ⇄ OpenAI directly (lowest latency, built-in echo cancellation and
 * barge-in). Everything that matters for correctness goes through our backend:
 *   function calls → POST /api/voice/tool        (same tools, gates and verified state as chat)
 *   transcripts    → POST /api/voice/transcript  (shared conversation memory, kept in order)
 *   usage          → POST /api/voice/usage       (cost budget + observability)
 */

import type { AgentEvent, ChaosConfig, VoiceSessionResponse, VoiceToolResult, VoiceUsageResponse } from "./api";
import { API_BASE, ApiError } from "./api";

export type VoiceState =
  | "idle"
  | "connecting"
  | "listening"
  | "user_speaking"
  | "thinking"
  | "tool_running"
  | "speaking"
  | "interrupted"
  | "error";

export interface VoiceHandlers {
  onState(state: VoiceState): void;
  onUserSpeechStart(itemId: string): void;
  onUserTranscript(itemId: string, text: string, final: boolean): void;
  onAssistantStart(responseId: string): void;
  onAssistantDelta(responseId: string, delta: string): void;
  onAssistantDone(responseId: string, interrupted: boolean): void;
  onToolEvents(events: AgentEvent[]): void;
  onUsage(usage: { costUsd: number; inputTokens: number; outputTokens: number; latencyMs?: number }): void;
  onError(message: string, fatal: boolean): void;
  onEnded(reason: string): void;
}

type ServerEvent = { type: string; [k: string]: unknown };

interface Deferred {
  promise: Promise<string>;
  resolve: (text: string) => void;
}

function deferred(): Deferred {
  let resolve!: (t: string) => void;
  const promise = new Promise<string>((r) => (resolve = r));
  return { promise, resolve };
}

async function post<T>(path: string, body: unknown, chaos?: ChaosConfig | null): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(chaos ? { "x-chaos": JSON.stringify(chaos) } : {}) },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail: { code?: string; message?: string } | undefined;
    try {
      detail = (await res.json())?.detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, detail?.code ?? `http_${res.status}`, detail?.message ?? `Voice request failed (${res.status})`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

export class RealtimeVoice {
  private pc?: RTCPeerConnection;
  private dc?: RTCDataChannel;
  private mic?: MediaStream;
  private audioEl?: HTMLAudioElement;
  private ctx?: AudioContext;
  micAnalyser?: AnalyserNode;
  outAnalyser?: AnalyserNode;

  private model = "";
  private state: VoiceState = "idle";
  private assistantAudioPlaying = false;
  private activeResponseId?: string;
  private interruptedResponses = new Set<string>();
  private responseText = new Map<string, string>();
  private pendingCalls = new Map<string, Promise<{ callId: string; output: string }>[]>();
  private userTranscripts = new Map<string, Deferred>();
  private persistChain: Promise<unknown> = Promise.resolve();
  private speechStoppedAt?: number;
  private latencyByResponse = new Map<string, number>();
  private maxTimer?: ReturnType<typeof setTimeout>;
  private ended = false;

  constructor(
    private sessionId: string,
    private handlers: VoiceHandlers,
    private chaos: () => ChaosConfig | null,
  ) {}

  // ───────────────────────── lifecycle ─────────────────────────

  async start(): Promise<void> {
    this.setState("connecting");
    try {
      this.mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch {
      throw new ApiError(0, "mic_denied", "Microphone access was blocked. Allow it in your browser, or continue in chat.");
    }

    const session = await post<VoiceSessionResponse>("/api/voice/session", { session_id: this.sessionId }, this.chaos());
    this.model = session.model;

    const pc = new RTCPeerConnection();
    this.pc = pc;
    this.audioEl = new Audio();
    this.audioEl.autoplay = true;
    pc.ontrack = (e) => {
      this.audioEl!.srcObject = e.streams[0];
      this.outAnalyser = this.analyse(e.streams[0]);
    };
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
        this.handlers.onError("The voice connection dropped. Your conversation is saved — reconnect or continue in chat.", true);
        void this.stop("connection_lost");
      }
    };
    this.mic.getTracks().forEach((t) => pc.addTrack(t, this.mic!));
    this.micAnalyser = this.analyse(this.mic);

    const dc = pc.createDataChannel("oai-events");
    this.dc = dc;
    dc.onmessage = (e) => this.onServerEvent(JSON.parse(e.data as string) as ServerEvent);
    dc.onopen = () => {
      this.setState("listening");
      // Let the assistant greet (or welcome back) without waiting for the user.
      this.send({ type: "response.create" });
    };

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const sdp = await fetch(session.rtc_url, {
      method: "POST",
      body: offer.sdp,
      headers: { Authorization: `Bearer ${session.client_secret}`, "Content-Type": "application/sdp" },
    });
    if (!sdp.ok) throw new ApiError(sdp.status, "rtc_failed", "Couldn't connect the voice call. Please try again.");
    await pc.setRemoteDescription({ type: "answer", sdp: await sdp.text() });

    this.maxTimer = setTimeout(() => void this.stop("max_duration"), session.max_duration_s * 1000);
  }

  async stop(reason = "user"): Promise<void> {
    if (this.ended) return;
    this.ended = true;
    clearTimeout(this.maxTimer);
    this.dc?.close();
    this.pc?.getSenders().forEach((s) => s.track?.stop());
    this.pc?.close();
    this.mic?.getTracks().forEach((t) => t.stop());
    if (this.audioEl) this.audioEl.srcObject = null;
    await this.ctx?.close().catch(() => undefined);
    await this.persistChain.catch(() => undefined); // flush transcripts before ending
    await post("/api/voice/end", { session_id: this.sessionId }).catch(() => undefined);
    this.setState("idle");
    this.handlers.onEnded(reason);
  }

  setMuted(muted: boolean) {
    this.mic?.getAudioTracks().forEach((t) => (t.enabled = !muted));
  }

  /** Inject a typed user message, e.g. "Yes, go ahead" from the confirmation card. */
  sendText(text: string) {
    this.send({
      type: "conversation.item.create",
      item: { type: "message", role: "user", content: [{ type: "input_text", text }] },
    });
    this.send({ type: "response.create" });
  }

  // ───────────────────────── server events ─────────────────────────

  private onServerEvent(ev: ServerEvent) {
    switch (ev.type) {
      case "input_audio_buffer.speech_started": {
        const itemId = String(ev.item_id);
        if (this.assistantAudioPlaying && this.activeResponseId) {
          // Barge-in: the server cancels the response (interrupt_response) and truncates
          // its audio; we cut local playback immediately and mark the turn.
          this.interruptedResponses.add(this.activeResponseId);
          this.send({ type: "output_audio_buffer.clear" });
          this.setState("interrupted");
        } else {
          this.setState("user_speaking");
        }
        this.userTranscripts.set(itemId, deferred());
        this.enqueuePersist(itemId);
        this.handlers.onUserSpeechStart(itemId);
        break;
      }
      case "input_audio_buffer.speech_stopped":
        this.speechStoppedAt = performance.now();
        this.setState("thinking");
        break;
      case "conversation.item.input_audio_transcription.delta":
        this.handlers.onUserTranscript(String(ev.item_id), String(ev.delta ?? ""), false);
        break;
      case "conversation.item.input_audio_transcription.completed": {
        const id = String(ev.item_id);
        const text = String(ev.transcript ?? "").trim();
        this.handlers.onUserTranscript(id, text, true);
        this.userTranscripts.get(id)?.resolve(text);
        break;
      }
      case "conversation.item.input_audio_transcription.failed":
        this.userTranscripts.get(String(ev.item_id))?.resolve("");
        break;
      case "response.created": {
        const id = String((ev.response as { id: string }).id);
        this.activeResponseId = id;
        this.responseText.set(id, "");
        this.handlers.onAssistantStart(id);
        break;
      }
      case "response.output_audio_transcript.delta": {
        const id = String(ev.response_id);
        const delta = String(ev.delta ?? "");
        this.responseText.set(id, (this.responseText.get(id) ?? "") + delta);
        this.handlers.onAssistantDelta(id, delta);
        break;
      }
      case "output_audio_buffer.started":
        this.assistantAudioPlaying = true;
        if (this.speechStoppedAt != null) {
          const latencyMs = performance.now() - this.speechStoppedAt;
          if (this.activeResponseId) this.latencyByResponse.set(this.activeResponseId, latencyMs);
          this.handlers.onUsage({ costUsd: 0, inputTokens: 0, outputTokens: 0, latencyMs });
          this.speechStoppedAt = undefined;
        }
        this.setState("speaking");
        break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        this.assistantAudioPlaying = false;
        if (this.state === "speaking") this.setState("listening");
        break;
      case "response.function_call_arguments.done":
        this.runTool(String(ev.response_id), String(ev.call_id), String(ev.name), String(ev.arguments ?? "{}"));
        break;
      case "response.done":
        void this.onResponseDone(ev.response as { id: string; status: string; usage?: Record<string, unknown> });
        break;
      case "error": {
        const err = ev.error as { message?: string; code?: string } | undefined;
        // Benign barge-in races (cancelling/clearing something that already finished).
        const benign = err?.code === "response_cancel_not_active" || String(err?.message).includes("output_audio_buffer");
        if (!benign) {
          this.handlers.onError(err?.message ?? "Voice error", false);
        }
        break;
      }
    }
  }

  private runTool(responseId: string, callId: string, name: string, args: string) {
    this.setState("tool_running");
    const p = post<VoiceToolResult>(
      "/api/voice/tool",
      { session_id: this.sessionId, call_id: callId, name, arguments: args },
      this.chaos(),
    )
      .then((res) => {
        this.handlers.onToolEvents(res.events);
        return { callId, output: res.output };
      })
      .catch((e: unknown) => ({
        callId,
        output: JSON.stringify({ ok: false, error: "tool_unavailable", message: e instanceof Error ? e.message : "Tool failed" }),
      }));
    this.pendingCalls.set(responseId, [...(this.pendingCalls.get(responseId) ?? []), p]);
  }

  private async onResponseDone(resp: { id: string; status: string; usage?: Record<string, unknown> }) {
    const interrupted = resp.status === "cancelled" || this.interruptedResponses.has(resp.id);
    this.handlers.onAssistantDone(resp.id, interrupted);

    const text = this.responseText.get(resp.id) ?? "";
    if (text.trim()) {
      this.persistChain = this.persistChain.then(() =>
        post("/api/voice/transcript", { session_id: this.sessionId, role: "assistant", text, interrupted }).catch(() => undefined),
      );
    }
    if (resp.usage) {
      post<VoiceUsageResponse>("/api/voice/usage", {
        session_id: this.sessionId,
        model: this.model,
        usage: resp.usage,
        latency_ms: this.latencyByResponse.get(resp.id) ?? null,
        interrupted,
        transcript: text || null,
      })
        .then((u) =>
          this.handlers.onUsage({
            costUsd: u.cost_usd,
            inputTokens: Number(resp.usage?.input_tokens ?? 0),
            outputTokens: Number(resp.usage?.output_tokens ?? 0),
          }),
        )
        .catch(() => undefined);
    }

    // A response that called tools ends without speaking: return outputs, then continue.
    const calls = this.pendingCalls.get(resp.id);
    if (calls?.length) {
      this.pendingCalls.delete(resp.id);
      const outputs = await Promise.all(calls);
      if (this.ended) return;
      for (const { callId, output } of outputs) {
        this.send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: callId, output } });
      }
      this.send({ type: "response.create" });
      this.setState("thinking");
    } else if (!this.assistantAudioPlaying && this.state !== "user_speaking") {
      this.setState("listening");
    }
  }

  /** Keep transcript writes in spoken order even though transcription finishes late. */
  private enqueuePersist(itemId: string) {
    const d = this.userTranscripts.get(itemId)!;
    this.persistChain = this.persistChain
      .then(() => Promise.race([d.promise, new Promise<string>((r) => setTimeout(() => r(""), 15000))]))
      .then((text) =>
        text ? post("/api/voice/transcript", { session_id: this.sessionId, role: "user", text }).catch(() => undefined) : undefined,
      );
  }

  // ───────────────────────── utils ─────────────────────────

  private analyse(stream: MediaStream): AnalyserNode {
    this.ctx ??= new AudioContext();
    const analyser = this.ctx.createAnalyser();
    analyser.fftSize = 256;
    analyser.smoothingTimeConstant = 0.7;
    this.ctx.createMediaStreamSource(stream).connect(analyser);
    return analyser;
  }

  private send(event: Record<string, unknown>) {
    if (this.dc?.readyState === "open") this.dc.send(JSON.stringify(event));
  }

  private setState(s: VoiceState) {
    this.state = s;
    this.handlers.onState(s);
  }
}
