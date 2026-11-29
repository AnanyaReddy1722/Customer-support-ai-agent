"""Export the API wire contract as one JSON Schema for TypeScript generation.

Run from apps/api:  python scripts/export_schema.py ../web/lib/generated/api-schema.json
Then in apps/web:   npm run gen:types
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import BaseModel, ConfigDict

from app.agent.events import AgentEvent
from app.core.chaos import ChaosConfig
from app.routers.chat import ChatRequest, SessionView
from app.routers.observability import Metrics, TraceDetail, TraceSummary
from app.routers.voice import VoiceSessionResponse, VoiceUsageResponse
from app.voice.service import VoiceToolResult


class WireContract(BaseModel):
    """Root object so every type lands in one schema with shared $defs."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    event: AgentEvent  # type: ignore[valid-type]
    chat_request: ChatRequest
    session_view: SessionView
    voice_session: VoiceSessionResponse
    voice_tool_result: VoiceToolResult
    voice_usage: VoiceUsageResponse
    trace_summary: TraceSummary
    trace_detail: TraceDetail
    metrics: Metrics
    chaos: ChaosConfig


out = Path(sys.argv[1])
out.parent.mkdir(parents=True, exist_ok=True)
schema = WireContract.model_json_schema(mode="serialization")


def _strip_property_titles(node: object) -> None:
    """Pydantic titles every field; json2ts would turn each into a named alias type."""
    if isinstance(node, dict):
        for prop in (node.get("properties") or {}).values():
            if isinstance(prop, dict):
                prop.pop("title", None)
        for value in node.values():
            _strip_property_titles(value)
    elif isinstance(node, list):
        for item in node:
            _strip_property_titles(item)


_strip_property_titles(schema)
out.write_bytes((json.dumps(schema, indent=2) + "\n").encode("utf-8"))  # LF on every OS
print(f"wrote {out} ({len(schema['$defs'])} types)")
