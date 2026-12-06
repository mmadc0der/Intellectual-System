"""Small native DeepSeek Harness entry point; ontology data is the public demo only."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import uuid
from importlib.resources import files
from pathlib import Path

DEFAULT_MODEL = "deepseek-v4-flash"
_TOOL_PREFIX = "mcp__ontology__"
_ABSTAIN_EN = "The ontology did not return enough evidence to answer that question."
_ABSTAIN_RU = "В онтологии не нашлось достаточно данных для ответа."


def _skill(role: str) -> str:
    """Load the known, shipped system-prompt asset, not a local project document."""
    raw = files(__package__).joinpath("skills", role, "SKILL.md").read_text(encoding="utf-8")
    return raw.split("---", 2)[2].strip()


def _plugin(id_: str, name: str, **config: object) -> dict:
    row = {"id": id_, "name": f"@deepseek-ai/dsh-{name}"}
    if config:
        row["config"] = config
    return row


def _configuration(workspace: Path) -> list[dict]:
    """Build a patch for the official sdk-minimal profile."""
    ontology = _plugin(
        "ontology-mcp",
        "mcp-client",
        serverName="ontology",
        transport="stdio",
        command=sys.executable,
        args=["-m", "intellectual_system.mcp_server"],
        cwd=str(workspace),
        startupTimeoutMs=5_000,
        toolCallTimeoutMs=10_000,
        failOnStartupError=True,
        reconnect={"enabled": False},
    )
    # The MCP entry belongs to the child preset, not the Host/root layer.
    return [
        {"id": id_, "disabled": True}
        for id_ in (
            "tool-fs", "persistent-bash", "persistent-pwsh",
            "terminal-bash", "terminal-pwsh", "session-log-deepseek",
            "plugin-package-inventory-deepseek",
        )
    ] + [
        {"insert": [
            _plugin("root-persona", "persona", prefix=_skill("root"), includeRuntimeContext=False),
            _plugin("native-subagent", "subagent", maxDepth=1, maxActiveSubagents=1),
            _plugin("native-spawn", "subagent-spawn-in-process"),
            _plugin("agent-preset-registry", "agent-preset-registry"),
            _plugin("ontology-preset", "agent-preset", id="ontology", plugins=[
                _plugin("child-persona", "persona", prefix=_skill("ontology"), includeRuntimeContext=False),
                ontology,
            ]),
            _plugin("delegate-ontology", "tool-subagent", provider="spawn",
                    toolName="delegate_ontology", agentPreset="ontology", maxDepth=1),
        ]},
    ]


def _assistant_text(event: dict) -> str:
    data = event.get("data", {})
    message = data.get("message", data)
    return "".join(
        block.get("text", "") for block in message.get("content", [])
        if block.get("type") == "text"
    ).strip()


def _json_object(text: str) -> dict:
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text.strip(), re.DOTALL | re.IGNORECASE)
    try:
        result = json.loads(fence[1] if fence else text)
    except ValueError:
        return {}
    return result if isinstance(result, dict) else {}


def _supports_shipment_result(answer: str, results: list[dict]) -> bool:
    """Check result shape and ID provenance, not semantic correctness of the SPARQL."""
    structured = _json_object(answer)
    status = structured.get("status")
    if status == "no_results":
        return any(
            (result.get("kind") == "select" and result.get("rows") == [] and result.get("truncated") is False)
            or (result.get("kind") == "ask" and result.get("boolean") is False)
            for result in results
        )
    if status == "ok":
        ids = structured.get("shipment_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(item, str) for item in ids):
            return False
        observed = {
            term.get("value")
            for result in results if result.get("kind") == "select" and result.get("truncated") is False
            for row in result.get("rows", [])
            for term in row.values() if isinstance(term.get("value"), str)
        }
        return set(ids) <= observed
    return True


def _grounded_answer(root_id: str, notifications: list, question: str) -> str:
    children = set()
    ontology_calls = {}
    results = {}
    queried = set()
    finished = set()
    received = set()
    answer = ""
    terminal = None
    for notice in notifications:
        payload = notice.payload
        if notice.method == "subagent.started" and payload.get("parentSessionId") == root_id:
            children.add(payload["childSessionId"])
        elif notice.method == "subagent.finished" and payload.get("parentSessionId") == root_id:
            if payload.get("status") == "ok":
                finished.add(payload["childSessionId"])
        elif notice.method == "session.event":
            session = payload.get("sessionId")
            event = payload.get("event", {})
            data = event.get("data", {})
            if session in children and event.get("type") == "tool/call":
                if data.get("name", "").startswith(_TOOL_PREFIX):
                    ontology_calls[session, data["callId"]] = data["name"]
            elif session in children and event.get("type") == "tool/result":
                message = data.get("message", {})
                key = (session, message.get("source", {}).get("callId"))
                if key in ontology_calls and not data.get("error") and not message.get("isError") and not any(
                    block.get("isError", False) for block in message.get("content", [])
                ):
                    tool = ontology_calls[key]
                    if tool == f"{_TOOL_PREFIX}query_ontology":
                        parsed = [
                            _json_object(block.get("text", "")) for block in message.get("content", [])
                            if block.get("type") == "text"
                        ]
                        valid = [item for item in parsed if item.get("kind") in ("select", "ask")]
                        if valid:
                            queried.add(session)
                            results.setdefault(session, []).extend(valid)
                    else:
                        queried.add(session)
            elif session == root_id and event.get("type") == "user/message":
                source = data.get("source", {})
                if source.get("kind") == "subagent-settled":
                    received.add(source.get("senderSessionId"))
            elif session == root_id and event.get("type") == "assistant/message":
                if queried & received and (text := _assistant_text(event)):
                    answer = text
            elif session == root_id and event.get("type") == "turn/end":
                terminal = data.get("reason", {}).get("kind")
    if terminal in {"error", "max-tokens", "aborted"}:
        raise RuntimeError("The root ontology turn did not complete successfully.")
    verified = queried & received & finished
    if answer and verified and _supports_shipment_result(
        answer, [result for session in verified for result in results.get(session, [])]
    ):
        return answer
    return _ABSTAIN_RU if any("\u0400" <= letter <= "\u04ff" for letter in question) else _ABSTAIN_EN


def run_question(
    question: str,
    *,
    model: str = DEFAULT_MODEL,
    base_url: str | None = None,
    api_key: str | None = None,
) -> str:
    """Run one user-approved public-demo question. The question and public results go to the model.

    Each invocation uses a fresh temporary Harness home and empty model workspace.
    Do not put private drafts, confidential data or credentials in the question.
    """
    if not question.strip():
        raise ValueError("An ontology question is required.")
    if not (api_key or os.environ.get("DEEPSEEK_API_KEY")):
        raise ValueError("Set DEEPSEEK_API_KEY before running the live Harness.")
    try:
        from deepseek_harness import DeepSeekHarness
        from deepseek_harness.errors import HarnessError
    except ImportError as exc:
        raise ValueError("Install the DeepSeek Harness extra with `uv sync --extra dsh`.") from exc
    from pydantic import BaseModel

    class WaitResult(BaseModel):
        pass

    with tempfile.TemporaryDirectory(prefix="isys-dsh-") as directory:
        root = Path(directory)
        workspace = root / "workspace"
        workspace.mkdir()
        patch = root / "ontology.patch.yml"
        # JSON is a YAML subset and keeps the config data-only.
        patch.write_text(json.dumps(_configuration(workspace), ensure_ascii=False), encoding="utf-8")
        try:
            with DeepSeekHarness(
                dsh_home=str(root / "home"), cwd=str(workspace), profile="sdk-minimal",
                patches=(str(patch),), provider="deepseek-official", model=model,
                base_url=base_url, api_key=api_key, max_tokens=2048,
                env={"HOME": str(root), "USERPROFILE": str(root), "XDG_CACHE_HOME": str(root / "cache")},
                request_timeout_seconds=90,
            ) as harness:
                client = harness.client
                session_id = f"ontology-root-{uuid.uuid4().hex}"
                events = []
                with client.subscribe_session_notifications(session_id) as subscription:
                    # Use session/prompt (not slash command routing) for plain question input.
                    client.session_prompt(session_id, [{"type": "text", "text": question}])
                    # The delegation tool returns on launch, so wait for the full native tree.
                    client.request(
                        "session/wait", {"sessionId": session_id},
                        response_model=WaitResult,
                        on_notification=events.append, notification_subscription=subscription,
                    )
                return _grounded_answer(session_id, events, question)
        except HarnessError as exc:
            raise RuntimeError("The DeepSeek Harness runtime reported a protocol or transport error.") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask the public demo ontology through DeepSeek Harness.")
    parser.add_argument("question", help="Public-demo question only; do not include private drafts or secrets.")
    parser.add_argument("--model", default=os.environ.get("DSH_MODEL", DEFAULT_MODEL))
    parser.add_argument("--base-url", help="Compatible endpoint override (or use DEEPSEEK_BASE_URL).")
    args = parser.parse_args(argv)
    try:
        answer = run_question(args.question, model=args.model, base_url=args.base_url)
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"DeepSeek Harness did not complete ({type(exc).__name__}). Check the endpoint, model, and MCP setup.\n")
    print(answer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
