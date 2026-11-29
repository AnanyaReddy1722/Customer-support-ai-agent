"""Voice smoke test without a microphone.

Mints a voice session through OUR backend (same config the browser gets), connects to
OpenAI Realtime over WebSocket with the ephemeral token, switches output to text, and
relays every function call through /api/voice/tool exactly as the browser client does.
Validates: session config acceptance, tool schemas, the relay, the two-phase confirm, and
shared memory (transcripts land in the same session the chat UI reads).

Usage (stack running):  python scripts/voice_smoke.py
"""

from __future__ import annotations

import asyncio
import sys
import time
import uuid

import httpx
from openai import AsyncOpenAI

API = "http://127.0.0.1:8000"
TURNS = [
    "Hi, I'm alice@demo.test and my PIN is 4821. Can you refund my latest invoice? "
    "I'm not using the extra seats.",
    "Yes, please go ahead.",
]


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sid = "voicesmoke" + uuid.uuid4().hex[:10]
    async with httpx.AsyncClient(base_url=API, timeout=60) as http:
        r = await http.post("/api/voice/session", json={"session_id": sid})
        r.raise_for_status()
        sess = r.json()
        print(f"session minted: model={sess['model']} max={sess['max_duration_s']}s")

        client = AsyncOpenAI(api_key=sess["client_secret"])
        async with client.realtime.connect(model=sess["model"]) as conn:
            await conn.session.update(session={"type": "realtime", "output_modalities": ["text"]})
            for text in TURNS:
                print(f"\nUSER: {text}")
                await conn.conversation.item.create(
                    item={
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                    }
                )
                await http.post(
                    "/api/voice/transcript", json={"session_id": sid, "role": "user", "text": text}
                )
                await conn.response.create()
                while True:  # one user turn may need several responses (tool → speak)
                    calls, reply, t0 = [], "", time.perf_counter()
                    async for ev in conn:
                        if ev.type == "response.output_text.delta":
                            reply += ev.delta
                        elif ev.type == "response.function_call_arguments.done":
                            calls.append((ev.call_id, ev.name, ev.arguments))
                        elif ev.type == "error":
                            print("  REALTIME ERROR:", ev.error.message)
                        elif ev.type == "response.done":
                            u = ev.response.usage
                            print(
                                f"  [response {ev.response.status} in "
                                f"{(time.perf_counter() - t0) * 1000:.0f}ms, "
                                f"tokens {u.input_tokens if u else '?'}→"
                                f"{u.output_tokens if u else '?'}]"
                            )
                            break
                    for call_id, name, args in calls:
                        res = (
                            await http.post(
                                "/api/voice/tool",
                                json={
                                    "session_id": sid,
                                    "call_id": call_id,
                                    "name": name,
                                    "arguments": args,
                                },
                            )
                        ).json()
                        kinds = [e["type"] for e in res["events"]]
                        print(f"  TOOL {name}({args[:80]}) → {res['output'][:140]}  events={kinds}")
                        await conn.conversation.item.create(
                            item={
                                "type": "function_call_output",
                                "call_id": call_id,
                                "output": res["output"],
                            }
                        )
                    if calls:
                        await conn.response.create()
                        continue
                    print(f"AGENT: {reply}")
                    await http.post(
                        "/api/voice/transcript",
                        json={"session_id": sid, "role": "assistant", "text": reply},
                    )
                    break

        view = (await http.get(f"/api/sessions/{sid}")).json()
        print(
            "\nshared memory → session transcript:",
            [f"{m['role']}: {m['content'][:40]}" for m in view["messages"]],
        )
        print("verified customer in session:", (view["customer"] or {}).get("full_name"))
        await http.post("/api/voice/end", json={"session_id": sid})


if __name__ == "__main__":
    asyncio.run(main())
