"""Verify the actual Web profile through its authenticated browser HTTP endpoints."""

import http.cookiejar
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import ThreadingHTTPServer
from importlib.resources import files
from urllib import error, parse, request

import pytest

from intellectual_system.web import (
    CHILD_PRESET, ROOT_PRESET, _local_home, _native_command, _web_environment, _web_patch,
)
from test_harness import ScriptedDeepSeek


def test_native_profile_scopes_and_environment(tmp_path, monkeypatch):
    ontology = tmp_path / "demo.ttl"
    patch = {row["id"]: row for row in _web_patch(tmp_path, ontology) if "id" in row}
    assert patch["agent-preset-registry"]["config"]["default"] == ROOT_PRESET
    assert patch["preset-standard"]["disabled"] and patch["preset-minimal"]["disabled"]
    assert patch["session-log-deepseek"]["disabled"]
    roots, children = _web_patch(tmp_path, ontology)[-1]["insert"]
    root_tools = roots["config"]["plugins"]
    assert [row["id"] for row in root_tools] == ["root-persona", "delegate-ontology"]
    assert root_tools[-1]["config"]["agentPreset"] == CHILD_PRESET
    assert root_tools[-1]["config"]["maxDepth"] == 1
    child_mcp = children["config"]["plugins"][-1]["config"]
    assert child_mcp["transport"] == "stdio"
    assert child_mcp["command"] == sys.executable
    assert child_mcp["env"] == {"ISYS_ONTOLOGY_TTL": str(ontology)}

    monkeypatch.setenv("DSH_HOME", "/untrusted-global-home")
    monkeypatch.setenv("ISYS_ONTOLOGY_TTL", "/stale.ttl")
    home = _local_home(tmp_path)
    assert home == tmp_path / ".dsh" / "ontology-web"
    assert _web_environment(home, ontology)["DSH_HOME"] == str(home)
    assert _web_environment(home, ontology)["ISYS_ONTOLOGY_TTL"] == str(ontology)
    assert "ISYS_ONTOLOGY_TTL" not in _web_environment(home, None)


def test_native_flags(tmp_path):
    pytest.importorskip("deepseek_harness_runtime")
    patch = tmp_path / "profile.yml"
    command = _native_command(patch=patch, port=3080, no_open=True)
    assert command[1:] == ["web", "--patch", str(patch), "--host", "127.0.0.1",
                           "--port", "3080", "--no-open"]


def _rpc(browser, base, endpoint, arguments):
    payload = {"type": "client-request", "rpcId": uuid.uuid4().hex,
               "method": endpoint, "payload": {"args": arguments}}
    req = request.Request(base + "/api/" + endpoint, data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json", "Origin": base})
    with browser.open(req, timeout=5) as response:
        result = json.load(response)["result"]
    assert result["ok"], result
    return result.get("value")


def test_packaged_web_auth_native_agent_and_companion(tmp_path):
    pytest.importorskip("deepseek_harness_runtime")
    if os.name == "nt":
        pytest.skip("This process-lifecycle integration uses POSIX process group signalling.")
    try:
        model = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedDeepSeek)
        with socket.socket() as native, socket.socket() as companion:
            native.bind(("127.0.0.1", 0))
            companion.bind(("127.0.0.1", 0))
            web_port = native.getsockname()[1]
            widget_port = companion.getsockname()[1]
    except PermissionError:
        pytest.skip("This integration requires loopback sockets.")
    port = model.server_port
    model.requests = []
    worker = threading.Thread(target=model.serve_forever, daemon=True)
    worker.start()

    base = f"http://127.0.0.1:{web_port}"
    widget = f"http://127.0.0.1:{widget_port}"
    custom = tmp_path / "custom.ttl"
    custom.write_text(files("intellectual_system").joinpath("data", "corporate.ttl")
                      .read_text(encoding="utf-8").replace("S-001", "S-101"), encoding="utf-8")
    env = dict(os.environ, DEEPSEEK_API_KEY="fixture-not-a-secret",
               DEEPSEEK_BASE_URL=f"http://127.0.0.1:{port}/v1")
    launcher = subprocess.Popen(
        [sys.executable, "-m", "intellectual_system.web", "--repo-root", str(tmp_path),
         "--ontology", str(custom), "--port", str(web_port), "--widget-port", str(widget_port), "--no-open"],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )
    lines = queue.Queue()

    def read_output():
        assert launcher.stdout is not None
        for line in launcher.stdout:
            lines.put(line.strip())
        lines.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    try:
        url = None
        widget_ready = False
        for _ in range(25):
            try:
                line = lines.get(timeout=2)
            except queue.Empty:
                if launcher.poll() is not None:
                    break
                continue
            if line is None:
                break
            if line.startswith("dsh web: "):
                url = line.removeprefix("dsh web: ")
            elif line == "Ontology companion: " + widget + "/":
                widget_ready = True
            if url is not None and widget_ready:
                break
        if not (url and widget_ready):
            pytest.fail("The bundled native Web UI and companion did not both announce startup.")
        parsed = parse.urlsplit(url)
        assert (parsed.scheme, parsed.hostname, parsed.port) == ("http", "127.0.0.1", web_port)
        if "token" not in parse.parse_qs(parsed.query):
            pytest.fail("Native Web did not produce its expected login URL.")

        anonymous = request.build_opener(request.ProxyHandler({}))
        with pytest.raises(error.HTTPError) as denied:
            _rpc(anonymous, base, "session/create", {"request": {"cwd": str(tmp_path)}})
        assert denied.value.code in (401, 403)

        with pytest.raises(error.HTTPError) as denied:
            anonymous.open(base + "/isys-ontology/state", timeout=5)
        assert denied.value.code in (401, 403)

        browser = request.build_opener(request.ProxyHandler({}),
                                      request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        with browser.open(url, timeout=5) as html:
            assert html.status == 200 and not parse.urlsplit(html.geturl()).query
            markup = html.read()
        assert b"DeepSeek Harness" in markup
        assert b"@intellectual-system/dsh-ontology-ui" in markup
        with browser.open(base + "/isys-ontology/state", timeout=5) as response:
            state = json.load(response)
        assert state["graph"]["source"] == "local"
        assert state["graph"]["status"] == "connected"
        query_body = json.dumps({"sparql": "ASK { ?s <https://example.com/ontology#shipmentId> 'S-101' }"}).encode()
        def native_query(origin):
            return request.Request(base + "/isys-ontology/query", data=query_body,
                                   headers={"Content-Type": "application/json", "Origin": origin})
        with pytest.raises(error.HTTPError) as denied:
            browser.open(native_query("http://example.test"), timeout=5)
        assert denied.value.code == 403
        with browser.open(native_query(base), timeout=10) as response:
            assert json.load(response)["boolean"] is True

        created = _rpc(browser, base, "session/create", {"request": {"cwd": str(tmp_path)}})
        assert created["agentPreset"] == ROOT_PRESET
        session = created["sessionId"]
        receipt = _rpc(browser, base, "session/prompt", {"request": {
            "sessionId": session, "requestId": uuid.uuid4().hex, "mode": "queue",
            "content": [{"type": "text", "text": "Which VIP shipments have risk strictly above 0.7? Return JSON."}],
        }})
        assert receipt["accepted"]
        stop = time.monotonic() + 15
        while time.monotonic() < stop:
            wait = _rpc(browser, base, "session/wait", {"request": {
                "sessionId": session, "timeoutMs": 1500,
            }})
            root_text = json.dumps(wait["output"]["records"])
            if "S-101" in root_text and "S-003" in root_text:
                assert "S-001" not in root_text and "S-002" not in root_text
                break
            time.sleep(0.1)
        else:
            pytest.fail("The native Web session did not return the custom ontology's answer.")
        tool_sets = [set(tools) for tools, _ in model.requests]
        assert tool_sets[0] == {"delegate_ontology"}
        child_tools = [tools for tools in tool_sets if "mcp__ontology__query_ontology" in tools]
        expected = {
            "mcp__ontology__check_business_rule", "mcp__ontology__explain_relationship",
            "mcp__ontology__get_schema", "mcp__ontology__query_ontology", "mcp__ontology__resolve_entity",
            "list_mcp_resource_templates", "list_mcp_resources", "read_mcp_resource",
        }
        assert child_tools and all(tools == expected for tools in child_tools)
        assert all(tools == {"delegate_ontology"} for tools in tool_sets if tools not in child_tools)

        widget_query = request.Request(
            f"{widget}/api/query",
            data=json.dumps({"sparql": "PREFIX ent: <https://example.com/ontology#> SELECT ?id WHERE { ?s ent:shipmentId ?id . FILTER (?id = 'S-101') }"}).encode(),
            headers={"Content-Type": "application/json", "Origin": widget},
        )
        with anonymous.open(widget_query, timeout=5) as response:
            result = json.load(response)
        assert [row["id"]["value"] for row in result["rows"]] == ["S-101"]
        with anonymous.open(f"{widget}/api/state", timeout=5) as response:
            body = response.read()
        assert base.encode() in body
        if parsed.query.encode() in body:
            pytest.fail("The companion unexpectedly exposed the native login credential.")
    finally:
        if launcher.poll() is None:
            launcher.send_signal(signal.SIGINT)
            try:
                launcher.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(launcher.pid, signal.SIGKILL)
                launcher.wait()
        reader.join(timeout=3)
        model.shutdown()
        model.server_close()
        worker.join(timeout=3)
