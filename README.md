# Customer Support AI Agent

A full-stack support agent for **Lumora Workspace**, a fictional file-sync SaaS company. It works over **streaming chat** and **live voice**. It runs multi-step tool chains (verify identity → retrieve tier-specific policy → take an action), uses **confidence guardrails** that hand uncertain cases to a human, and includes an **observability drawer** that shows traces, latency, tokens and cost.

> Status: Days 1–6 of 7 are done: infrastructure, RAG, the agent graph and tools, streaming chat, voice, observability, fault injection, an eval suite with guardrail calibration, and AWS deployment as code (Terraform + GitHub Actions). Day 7 is the final README pass and the demo video.

## Architecture

```
Browser (Next.js 16)
  ├─ Chat  ── POST /api/chat/stream (SSE) ──►  FastAPI ── LangGraph agent ──► Tool registry
  ├─ Voice ── WebRTC ──► OpenAI Realtime          │            │                ├─ verify_customer
  │           └─ data channel tool calls ──► /api/voice/tool ─┘                ├─ search_policies ─► pgvector + FTS
  └─ Observability drawer ◄── trace events                                     ├─ get_billing_history
                                                                               ├─ issue_refund (limits in code)
Postgres 16 + pgvector: KB chunks, customers, refunds, tickets, checkpoints    ├─ update_account_field
Redis 7 (official image): rate limits, session budgets                         └─ create_escalation_ticket
```

| Layer | Path |
|---|---|
| Frontend | [apps/web](apps/web) |
| API and agent | [apps/api/app](apps/api/app) |
| RAG (chunker, ingest, retriever) | [apps/api/app/rag](apps/api/app/rag) |
| Knowledge base | [data/policies](data/policies) |
| Mock customers | [data/seed/customers.json](data/seed/customers.json) |
| Infra (Caddy, AWS) | [infra](infra) |

## Chunking choices

Support policies are **hierarchical and tier-specific**, so the [chunker](apps/api/app/rag/chunker.py) follows the document's structure instead of cutting fixed-size windows:

1. **Split on headings (H1–H3).** Every chunk knows its breadcrumb, e.g. `Refund Policy > Pro Tier Refunds > Monthly Plans`.
2. **Keep blocks whole.** Paragraphs, whole lists and whole tables are never split. Troubleshooting steps stay in order, and a refund-limit table is never cut in half.
3. **Pack blocks up to 450 tokens.** Long prose is split at sentence boundaries, with about 60 tokens of overlap, and only *within* a section.
4. **Merge fragments.** Sections under 35 tokens join the previous sibling, but only when both have the same parent and the same tier scope.
5. **Tier metadata.** A `<!-- tiers: pro -->` marker under a heading narrows which tiers a section applies to, and child sections inherit it. Retrieval filters on tier in SQL, so a Free user can never be answered from Pro-only policy.
6. **Contextual header.** The embedded text is `breadcrumb + "Applies to: Pro tier" + content`. The text shown as a citation stays clean.

The result is **50 chunks of 29–194 tokens** from 11 documents. Re-running ingest only re-embeds chunks whose content hash changed.

**Retrieval** is [hybrid](apps/api/app/rag/retriever.py): pgvector cosine search (HNSW index) combined with Postgres full-text search, then merged with Reciprocal Rank Fusion (k=60). Full-text search catches exact tokens that embeddings blur, such as `SYNC-507`, `2FA` and `SAML`. Each result keeps its **true cosine similarity**, because the confidence guardrail sets its threshold on similarity, not on the fused rank.

## Streaming protocol

`POST /api/chat/stream` returns `text/event-stream`. Every frame has a sequential `id:` and a `data:` line holding one JSON event. The event types form a single discriminated union, defined in [events.py](apps/api/app/agent/events.py):

| Event | UI effect |
|---|---|
| `step_start` / `step_end` | Live step timeline ("Verifying identity & account tier…", retries, durations) |
| `token` | Streams the draft answer, dimmed until the grounding check passes |
| `citation` | Numbered source chips on `[ref:chunk-id]` markers |
| `confidence` | Grounded / low-confidence / escalated badge with a score breakdown |
| `action_proposed`, `awaiting_confirmation` | Confirmation card; the graph pauses with `interrupt()` |
| `escalation` | Ticket card (id, team, first-response target) |
| `final` | Authoritative answer; replaces the draft when a guardrail withheld it |
| `llm_usage` | Per-turn tokens, cost estimate and time to first token |
| `error` | Error card; *Retry* resumes from the last checkpoint when `retryable` |

Design choices:
- **POST plus a fetch stream, not `EventSource`.** `EventSource` can't send a request body, and its auto-reconnect would replay the request and run the turn twice.
- **A turn always finishes on the server**, even if the browser disconnects. The result is saved and restored with `GET /api/sessions/{id}`, including any open confirmation card.
- **Each request is guarded before it starts:**
  - a Redis token-bucket rate limit per client IP (returns `429` with `Retry-After`);
  - one turn at a time per session (a second request gets `409`);
  - a cost budget per session.
- **A heartbeat comment every 15 seconds** keeps proxies from closing a quiet stream. Caddy is configured with `flush_interval -1` so it doesn't buffer the stream.

**Typed from one source of truth.** The Pydantic models are exported to JSON Schema and turned into TypeScript:
```bash
cd apps/api && python scripts/export_schema.py ../web/lib/generated/api-schema.json
cd ../web && npm run gen:types      # -> lib/generated/api.ts
```
The frontend reducer ([store/chat.ts](apps/web/store/chat.ts)) handles every event type, and TypeScript checks that none is missed. Adding an event on the backend makes the frontend build fail until the UI handles it.

## Voice mode

```
Browser ──WebRTC audio──► OpenAI Realtime (gpt-realtime; short-lived token minted by our API)
   │ data channel: function calls · transcripts · usage
   └─HTTP─► /api/voice/tool        same ToolRegistry, gates and verified state as chat
            /api/voice/transcript  appended to the same LangGraph thread → shared memory
            /api/voice/usage       session cost budget + latency/cost metrics
```

- **Interruption (barge-in).**
  - Semantic voice-activity detection runs with `interrupt_response: true`. When the customer starts speaking while the agent's audio is playing, the client sends `output_audio_buffer.clear`, so playback stops at once. The server cancels and truncates the response.
  - The turn is marked *interrupted* in the UI and in memory (`[interrupted by the customer]`), so the model knows what the customer didn't hear.
- **Two-phase confirmation.**
  - Calling `issue_refund` or `update_account_field` during voice only runs the policy pre-check, then stores the exact action on the server (Redis, 5-minute TTL).
  - The model has to read it back ("Shall I go ahead?"). Only `confirm_pending_action` executes the stored action, so the model can't change the amount after the customer said yes. Clicking the on-screen confirmation card also works: it injects "Yes, please go ahead" into the voice conversation.
- **Grounding before speaking.** Spoken audio can't be withdrawn, so voice doesn't use the after-the-fact judge. Low-similarity passages are withheld, and a low-confidence search returns a `guardrail` instruction to escalate instead of answering.
- **Shared memory.**
  - When a call starts, the instructions include the verified customer and a recap of the chat so far.
  - Voice transcripts are written to the same session in spoken order (the client keeps writes ordered even though transcription finishes late), so text chat continues where the call left off.
- **UX.**
  - A live dual waveform (customer and agent, from Web Audio analysers).
  - A state indicator: listening, you're speaking, thinking, checking account, speaking, interrupted.
  - Live transcripts, an end-of-speech → first-audio latency readout, cost, and a 5-minute cap.
  - Fallback to chat on microphone denial, connection loss or rate limits.
- **Testing without a microphone.** `python scripts/voice_smoke.py` runs a real Realtime session in text mode through the same relay. It checked a verify → billing → propose → "Shall I go ahead?" → confirm → refund chain end to end, at about 400–600ms per response.

## Models (chosen by benchmark; all configurable in `.env`)

| Role | Model | Why |
|---|---|---|
| Agent (tool calling) | `gpt-5.4-mini`, `reasoning_effort: none` | ~0.5–0.7s to first token for a tool call. Function tools in Chat Completions require `none`. |
| Fallback | `gpt-4.1-mini` | A different model family, so a problem with one model doesn't take out both. |
| Intent classifier | `gpt-5.4-nano` | ~0.4s to first token, accurate on intents. |
| Grounding judge | `gpt-5.4-mini` | Nano produced false "unsupported" flags. An over-strict judge escalates good answers. |
| Voice | `gpt-realtime` | Configurable, e.g. `gpt-realtime-2.1-mini` to cut cost. |

The judge only **labels** each sentence (`fact` or `other`, plus supported). The **score is computed in code from facts only**, so offers like "I can escalate this" can never trigger an escalation.

## Guardrail calibration and evals

Thresholds are set from measurements, not guessed. [apps/api/evals](apps/api/evals) holds two golden sets, and [run_evals.py](apps/api/evals/run_evals.py) runs them against the real models. Each run uses an isolated, freshly seeded `support_eval` database, so mutating scenarios (refunds, account changes) are independent and dev data is never touched.

```bash
cd apps/api
python -m evals.run_evals retrieval          # embeddings only, ~$0.001
python -m evals.run_evals all --repeat 3     # + 25 agent scenarios x 3, ~$0.30
```

The report lands in [evals/reports/latest.md](apps/api/evals/reports/latest.md). In CI it runs on demand ([evals.yml](.github/workflows/evals.yml)) and posts the report as the job summary.

**Retrieval** ([retrieval.yaml](apps/api/evals/datasets/retrieval.yaml)): 37 in-scope questions, each with the document and section that must come back. There are also tier-isolation probes and 14 out-of-scope questions, split into *far* (weather, recipes) and *near* (sounds like support, but the KB has no answer).

| | Result |
|---|---|
| hit@1 / hit@3 / MRR | **92% / 100% / 0.96** |
| Tier isolation (every chunk carries the user's tier or `all`) | ✅ 6/6 probes |
| Top-1 cosine, in scope | 0.325 – 0.747 (median 0.54) |
| Top-1 cosine, far off-topic | 0.068 – 0.137 |
| Top-1 cosine, near-topic | 0.157 – 0.465 |

The larger set changed the floor. The first estimate (0.38, from a handful of probes) silently dropped two real questions: "When will you hand me over to a human?" (0.325) and "Are you SOC 2 certified?" (0.364). **`RETRIEVAL_MIN_SIMILARITY` is now 0.32**, the highest floor that keeps 100% of in-scope questions and rejects 100% of far ones. It also filters 5 of 6 near-topic questions. The one that passes ("Can I get a job at Lumora?", 0.465) is what the grounding judge is for: a cosine floor alone can't separate "related" from "answerable". The similarity → confidence mapping moved with it (floor 0.30, ceiling 0.60), so a borderline match lands on *answer with caveat*.

**Agent** ([agent.yaml](apps/api/evals/datasets/agent.yaml)): 25 multi-turn scenarios covering refunds (happy path, decline, outside the window, above the tier limit, Enterprise contract fee), past-due blocks, allow-listed and forbidden account changes, identity (missing or wrong PIN), memory across turns, RAG, tier isolation, out-of-scope, unsupported claims, explicit human requests, security incidents, GDPR and prompt injection.

Assertions cover the tool chain (in order), tools that must never run, tools the code must refuse if attempted, the guardrail outcome, the escalation and ticket category, the confirmation card's tool, arguments and maximum amount, and regexes over the reply. After the last turn, SQL checks verify the database (e.g. *a refund of exactly $40 exists*, *no refund exists*).

| | Result (25 scenarios x 3 runs) |
|---|---|
| Pass rate | **100%** (75/75) |
| Latency p50 / p95 | 3.3 s / 7.0 s |
| Time to first token p50 | 2.2 s |
| Tool calls the model attempted that the code refused | 6 |
| Cost of the whole run | $0.27 |

The last row matters. The model was talked into calling `issue_refund` for $500 against a $40 invoice, or called `get_billing_history` before verifying. Each time the code-level gate refused it and the customer still got the right answer. The evals assert this defence in depth explicitly (`blocked_tools`, `max_action_amount`), separately from the agent's own discipline (`no_tools`).

**Confidence thresholds.** Every labelled turn's combined confidence is swept against the answer threshold:

| Answer threshold | Answerable turns cleared | Unanswerable turns cleared |
|---|---|---|
| 0.55 | 100% | 50% |
| **0.60** | 98% | **0%** |
| **0.75** (current) | 98% | 0% |
| 0.85 | 93% | 0% |
| 0.95 | 75% | 0% |

0.75 sits in the middle of the safe plateau (0.60–0.80). It has margin against confident wrong answers below and against needless escalations above. The 0.50 caveat floor puts the unanswerable turns that score 0.50–0.57 on *answer with caveat + offer a human* rather than a confident answer. The sample of unanswerable turns is small (6 labelled points), so the README states the plateau, not a single magic number.

**Found by the evals and fixed:**
- **One wrong PIN escalated to a human.** The policy says to escalate after three failures. The agent truthfully said "after 3 failed attempts I'll escalate", but that rule lived only in the system prompt, so the judge marked it unsupported and the guardrail escalated. The judge now receives the agent's code-enforced operating rules as evidence. Wrong-PIN turns went from 0.18 → 0.98 confidence.
- **Double confirmation.** The model sometimes asked "shall I go ahead?" in text before raising the confirmation card. The text-mode prompt now says the card *is* the confirmation. Voice keeps its spoken two-phase confirm.
- **Escalating without the reason.** On security, GDPR and past-due requests the agent opened the right ticket but skipped the policy: no "reset your password and revoke sessions", the 5-day ticket target instead of the 30-day privacy timeline, no "your account is past due". The agent now looks up the policy before any escalation. Past-due and cancelled accounts are flagged in its customer context.
- **Ignoring known account facts.** "How many seats am I paying for?" got the Pro price table instead of "5". The agent now answers from the verified customer record first.
- **Line endings.** Files written on Windows had CRLF endings, which would have broken the deploy scripts on Linux (found by shellcheck). `.gitattributes` now enforces LF.

**Found earlier in live testing (each has a regression test):**
- **Misleading field name.** The billing tool's `refundable_remaining` was read as "eligible". The tool now returns a policy-computed `refund_check`.
- **Judge missing context.** The judge didn't see the customer's own messages, so amounts they stated looked "unsupported".
- **Classifier judging the wrong message.** It sometimes classified an older unanswered message. The latest message is now passed separately.
- **Tool-grounded answers penalised.** Answers grounded in tool results were scored down for not searching the knowledge base.

## Observability

There's no external collector to run. A `TurnTrace` lives in a context variable for one turn, and LangGraph tasks inherit it, so graph nodes, **every LLM attempt** and every tool call attach spans without extra plumbing ([tracer.py](apps/api/app/observability/tracer.py)).
- **Storage.** Traces go to Postgres (`traces`: one row per chat turn, voice response or voice tool call, with spans as JSONB). Emails and PINs are **masked before storage**, and long text is truncated.
- **Prompts are kept.** Each LLM span stores the exact messages sent, the output, requested tool calls, tokens, estimated cost, time to first token, the attempt number and whether it was a fallback. Tool spans store arguments, results and retry counts.
- **API:**
  - `GET /api/sessions/{id}/traces` and `GET /api/traces/{id}` (full spans).
  - `GET /api/sessions/{id}/metrics` and `GET /api/metrics?window_hours=24`. Metrics are SQL aggregates: p50/p95 turn latency, p50/p95 time to first token, voice end-of-speech → first-audio p50, tokens, cost, tool errors, fallback turns, outcome mix, and cost per model.
- **UI drawer (Observability tab).**
  - Session metrics cards and a list of traces.
  - A **waterfall** per turn. Failed attempts appear in red, so retries, model fallback and the circuit breaker are visible at a glance.
  - Each span expands to show the full prompt and output.
  - A `trace` event at the end of each turn refreshes the drawer live.
- **Time to first token** is measured where the stream leaves the server (the first `token` event), which is what the user actually experiences.

## Fault injection (Chaos tab)

The UI sends an `x-chaos` header with each request. The API honours it only when `CHAOS_ENABLED=true`, and it affects only that request.

| Scenario | What you'll see |
|---|---|
| Primary 429 / timeout | Retries with backoff on the primary model, then the **fallback model** answers. After 3 agent failures the circuit breaker opens and skips the primary for 30 s. |
| Full outage | The agent call fails on every model → an error card → *Retry from where it stopped* resumes from the LangGraph checkpoint. Tools that already succeeded are not re-run. |
| Tool fails *once* | The step shows "retrying", then "recovered on attempt 2". Read-only tools only; tools that change data are never auto-retried. |
| Tool fails *always* | The agent gets a structured error and explains or escalates. The graph never crashes. |
| Slow knowledge base | Adds latency to `search_policies` (visible in the waterfall). |
| Voice + any LLM fault | Starting a call returns 503 → "Voice unavailable, continue in chat". |

On a 429 from our own rate limiter, the error card counts down `Retry-After`. Retry then re-sends the original message, because a request rejected before it started has no checkpoint to resume.

Injected faults never touch shared state. A session running chaos gets **its own circuit breaker**, so one reviewer's "full outage" doesn't push everyone else onto the fallback model ([test](apps/api/tests/test_llm_client.py)).

**Cost protection for the public demo:** 20 messages/min and 3 voice calls per 10 min per IP (Redis token buckets), a $1 budget per session, and a **global daily budget** (`DAILY_COST_BUDGET_USD`, default $10). Once the global budget is spent, new turns and voice calls get a 503 until midnight UTC.

## Local development

Prerequisites: Docker Desktop, Python 3.12, Node 22.

```bash
cp .env.example .env                     # add OPENAI_API_KEY
docker compose up -d postgres redis
docker compose run --rm migrate          # schema + mock customers
docker compose run --rm api python -m app.rag.ingest
docker compose up api web                # http://localhost:3000, API on :8000
```

Tests:
```bash
cd apps/api
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"   # bin/ on macOS/Linux
.venv/Scripts/python -m pytest
```
The integration tests use a throwaway `support_test` database and skip themselves when Postgres isn't running.

Local ports: Postgres on **5440** and Redis on **6380**. They are offset from the defaults so they don't clash with a natively installed Postgres or Redis/Memurai.

## Deployment (AWS)

Everything is code: [infra/terraform](infra/terraform) creates the AWS resources, and [.github/workflows](.github/workflows) tests and ships.

```
GitHub Actions ──OIDC──► IAM role (main branch only)
  CI: ruff · mypy · pytest · contract drift · tsc · eslint · next build · terraform validate · shellcheck
  Deploy: build ─► ECR (immutable SHA tags) ─► release bundle ─► S3 ─► SSM Run Command ─► deploy.sh
                                                                                  │
EC2 (Ubuntu 24.04, t3.small, Elastic IP, IMDSv2, no SSH) ◄────────────────────────┘
  docker compose: Caddy (TLS, :443) ─► web · api ─► Postgres+pgvector · Redis
  secrets: SSM Parameter Store ─► .env (0600)    logs: awslogs ─► CloudWatch
  backups: nightly pg_dump ─► S3 (30 days) + daily EBS snapshots (7)
```

**Deploy flow** ([deploy.sh](infra/deploy/deploy.sh)):
1. Render `.env` from SSM.
2. Pull images.
3. `compose up`: migrations, then knowledge-base ingest (idempotent), then api/web/caddy.
4. Wait for the API health check.
5. Atomically switch `current` to the new release.

If the API isn't healthy within 4 minutes, it **rolls back** to the previous release automatically. The API gets a 20 s graceful shutdown, so in-flight streamed answers finish during a deploy.

**Security:**
- **Network:** the security group admits only 80/443. There is no SSH key or port; shell access is `aws ssm start-session`.
- **Instance:** IMDSv2 with a hop limit of 1, so containers can't reach the instance role. The volume is encrypted. Postgres and Redis listen only on the Docker network.
- **Secrets:** GitHub holds no AWS keys, and the deploy role is scoped to this repo's `main` branch. The OpenAI key never passes through Terraform state.

**Monitoring:**
- **CloudWatch logs** for api, web, caddy and migrate (structured JSON).
- **Metric filters** for LLM turn errors and error logs, with an alarm.
- **Host checks:** EC2 auto-recovery on a failed system status check, and a reboot on a failed instance status check.
- **Alerts:** a CPU alarm and an external Route 53 HTTPS health check on `/healthz`. Everything notifies an SNS topic (optional email).

**One-time setup** (about 10 minutes; Terraform ≥ 1.6 and AWS CLI v2):
```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars      # acme_email, github_repo, region
terraform init && terraform apply
aws ssm put-parameter --name /support-agent/OPENAI_API_KEY --type SecureString --overwrite --value 'sk-...'
terraform output github_variables                 # → GitHub repo Settings → Variables → Actions
```

Then push to `main` (CI → Deploy), or deploy straight from a laptop with `infra/deploy/push-and-deploy.sh`. With no domain configured, the site is served at `https://<elastic-ip-with-dashes>.sslip.io` with a real Let's Encrypt certificate.

**Restore:** `sudo bash /opt/support-agent/current/infra/deploy/restore.sh latest --yes` on the host.

**Cost:** about $22/month: t3.small $15, 30 GB gp3 $2.40, public IPv4 $3.60, plus pennies for ECR, S3, CloudWatch and the health check. OpenAI usage is separate and capped by the daily budget.

## Mock customers for demos

| Email | PIN | Tier | Contract | Scenario |
|---|---|---|---|---|
| alice@demo.test | 4821 | Pro | active | $40 refund within 30 days (happy path) |
| bob@demo.test | 1177 | Free | active | Add-on refund outside the 7-day window → declined, with citation |
| carol@demo.test | 9034 | Enterprise | past_due | Seat change blocked → billing escalation |
| dave@demo.test | 6610 | Pro | cancelled | $300 refund > $100 limit → manager-approval ticket |
| erin@demo.test | 3359 | Enterprise | active | $420 true-up refund (under the $500 Enterprise limit) |

## Key trade-offs *(will be expanded)*
- **WebRTC directly to OpenAI Realtime instead of a server relay.** Lower voice latency and built-in barge-in. Tool calls and transcripts still pass through the backend, so guardrails and traces apply to voice too.
- **One EC2 host with Compose instead of ECS/RDS.** Cheap and gives identical local and production environments, at the cost of being a single point of failure. The path to ECS Fargate + RDS uses the same images.
- **Postgres for everything.** Vectors, full-text search, domain data and agent checkpoints live in one system, which means fewer moving parts.
