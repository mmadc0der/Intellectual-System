"""Offline native SDK check using a scripted, loopback DeepSeek-compatible endpoint."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from intellectual_system.harness import _configuration, _grounded_answer, run_question


def test_scoped_configuration(tmp_path):
    patch = _configuration(tmp_path)
    assert {"id": "session-log-deepseek", "disabled": True} in patch
    assert {"id": "persistent-bash", "disabled": True} in patch
    assert {"id": "tool-fs", "disabled": True} in patch
    host = {row["id"]: row for row in patch[-1]["insert"]}
    assert "ontology-mcp" not in host
    assert host["delegate-ontology"]["config"]["agentPreset"] == "ontology"
    scope = host["ontology-preset"]["config"]["plugins"]
    assert scope[-1]["config"]["args"] == ["-m", "intellectual_system.mcp_server"]


def _notice(method, **payload):
    return SimpleNamespace(method=method, payload=payload)


def _event(session, kind, **data):
    return _notice("session.event", sessionId=session, event={"type": kind, "data": data})


def test_abstention_requires_child_evidence():
    root, child = "r", "c"
    final = _event(root, "assistant/message", message={"content": [{"type": "text", "text": "Result"}]})
    start = _notice("subagent.started", parentSessionId=root, childSessionId=child)
    done = _notice("subagent.finished", parentSessionId=root, childSessionId=child, status="ok")
    call = _event(child, "tool/call", name="mcp__ontology__get_schema", callId="c1")
    received = _event(root, "user/message", source={"kind": "subagent-settled", "senderSessionId": child})
    success = _event(child, "tool/result", message={"source": {"callId": "c1"}, "content": [{"isError": False}]})
    failure = _event(child, "tool/result", message={"source": {"callId": "c1"}, "content": [{"isError": True}]})
    assert _grounded_answer(root, [start, call, success, done, received, final], "Question?") == "Result"
    assert "достаточно" in _grounded_answer(root, [start, call, failure, done, received, final], "Вопрос?")
    assert "enough evidence" in _grounded_answer(root, [final], "Question?")
    guessed = _event(root, "assistant/message", message={"content": [
        {"type": "text", "text": '{"status":"ok","shipment_ids":["S-002"]}'},
    ]})
    assert "enough evidence" in _grounded_answer(root, [start, call, success, done, received, guessed], "Question?")


class ScriptedDeepSeek(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = request["messages"]
        functions = {t["name"]: t for t in request.get("tools", [])}
        self.server.requests.append((functions, messages))
        tool_results = [
            block for message in messages for block in message.get("content", [])
            if isinstance(block, dict) and block["type"] == "tool_result"
        ]
        block, arg = {"type": "text", "text": ""}, None
        response = ""
        if "mcp__ontology__get_schema" in functions:
            if not tool_results:
                block, arg = self.call("mcp__ontology__get_schema", {"context": "all"})
            elif tool_results[-1]["tool_use_id"].endswith("get_schema"):
                sparql = """PREFIX ent: <https://example.com/ontology#>
SELECT ?id WHERE {
  ?customer a ent:VIPTier .
  ?order ent:placedBy ?customer .
  ?shipment a ent:Shipment ; ent:partOfOrder ?order ;
            ent:shipmentId ?id ; ent:risk_score ?risk .
  FILTER (?risk > 0.7)
} ORDER BY ?id"""
                block, arg = self.call("mcp__ontology__query_ontology", {"sparql": sparql})
            else:
                ids = sorted(set(re.findall(r"S-\d{3}", json.dumps(tool_results[-1]["content"]))))
                response = "QUERY_EVIDENCE: " + ", ".join(ids)
        elif not tool_results:
            block, arg = self.call("delegate_ontology", {
                "description": "Retrieve risky VIP shipments",
                "prompt": "Find VIP shipment IDs with risk strictly greater than 0.7.",
            })
        elif "QUERY_EVIDENCE:" in json.dumps(messages):
            ids = sorted(set(re.findall(r"S-\d{3}", json.dumps(messages))))
            response = json.dumps({"status": "ok", "shipment_ids": ids})
        else:
            response = "Waiting for the ontology findings."
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def event(kind, **data):
            data["type"] = kind
            payload = f"event: {kind}\ndata: {json.dumps(data)}\n\n"
            self.wfile.write(payload.encode())

        event("message_start", message={
            "id": "msg_fixture", "type": "message", "role": "assistant", "model": request["model"],
            "content": [], "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        })
        if arg is not None or response:
            event("content_block_start", index=0, content_block=block)
            if arg is not None:
                delta = {"type": "input_json_delta", "partial_json": json.dumps(arg)}
            else:
                delta = {"type": "text_delta", "text": response}
            event("content_block_delta", index=0, delta=delta)
            event("content_block_stop", index=0)
        event("message_delta", delta={
            "stop_reason": "tool_use" if arg is not None else "end_turn", "stop_sequence": None,
        }, usage={"output_tokens": 1})
        event("message_stop")

    @staticmethod
    def call(name, arguments):
        return {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": {}}, arguments



def test_native_spawn_and_mcp():
    pytest.importorskip("deepseek_harness")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedDeepSeek)
    except PermissionError:
        pytest.skip("This test needs a loopback socket")
    server.requests = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_question("Which VIP shipments have risk strictly above 0.7? Return JSON.",
                              base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="fixture-not-a-secret")
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    requests = server.requests
    assert json.loads(result) == {"status": "ok", "shipment_ids": ["S-001", "S-003"]}
    tool_sets = [set(tools) for tools, _ in requests]
    assert tool_sets[0] == {"delegate_ontology"}
    expect = {"query_ontology", "get_schema", "resolve_entity", "check_business_rule", "explain_relationship"}
    child_tools = [tools for tools in tool_sets if "mcp__ontology__get_schema" in tools]
    assert child_tools and all({f"mcp__ontology__{tool}" for tool in expect} <= tools for tools in child_tools)
    assert all(not {"bash", "pwsh", "read_image", "read_file"} & tools for tools in tool_sets)
    assert all(tools == {"delegate_ontology"} for tools in tool_sets if tools not in child_tools)
    assert all("fixture-not-a-secret" not in json.dumps(messages) for _, messages in requests)
    assert any("toolu_mcp__ontology__query_ontology" in json.dumps(messages)
               for _, messages in requests)
