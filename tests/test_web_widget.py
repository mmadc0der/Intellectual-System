from contextlib import contextmanager
from http.client import HTTPConnection
from importlib.resources import files
import json
import shutil
import subprocess
from threading import Thread

import pytest

from intellectual_system.web_widget import make_server


@contextmanager
def _panel(*, web_url="http://127.0.0.1:8123/session", ttl_path=None):
    server = make_server(0, web_url, ttl_path=ttl_path)
    assert server.server_address[0] == "127.0.0.1"
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive()


def _request(port, method, path, *, headers=None, body=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=7)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


def _query(port, query, *, origin=None):
    status, headers, body = _request(port, "POST", "/api/query",
        headers={"Origin": origin or f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
        body=json.dumps({"sparql": query}))
    return status, headers, json.loads(body)


def test_native_link_graph_state_and_query():
    with _panel() as port:
        status, headers, html = _request(port, "GET", "/")
        assert status == 200 and b"<title>Ontologies" in html
        assert headers["X-Frame-Options"] == "DENY"
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert "Access-Control-Allow-Origin" not in headers
        assert _request(port, "GET", "/app.css")[0] == 200
        assert _request(port, "GET", "/app.js")[0] == 200
        assert _request(port, "GET", "/../ontology.py")[0] == 404

        status, _, body = _request(port, "GET", "/api/state")
        state = json.loads(body)
        assert status == 200 and state["graph"]["source"] == "demo"
        assert state["graph"]["status"] == "connected"
        assert {label["language"] for label in state["graph"]["labels"]} == {"en", "ru"}
        assert state["webUrl"] == "http://127.0.0.1:8123/session"
        assert any(label["language"] == "ru" for item in state["schema"]["classes"] for label in item["labels"])

        status, headers, result = _query(port, state["sampleQuery"])
        assert status == 200 and result["kind"] == "select"
        assert "Access-Control-Allow-Origin" not in headers
        assert result["variables"] == ["id", "risk"]
        assert [row["id"]["value"] for row in result["rows"]] == ["S-001", "S-003"]
        assert _query(port, "ASK { ent:Customer_Beta a ent:Customer }")[2]["boolean"] is True
        assert _query(port, "ASK FROM <file:///private.ttl> { ?s ?p ?o }")[2]["error"]["code"] == "query_not_allowed"


def test_rebinding_csrf_and_bad_body_requests_are_rejected():
    with _panel() as port:
        assert _request(port, "GET", "/", headers={"Host": f"evil.invalid:{port}"})[0] == 403
        assert _request(port, "GET", "/api/state", headers={"Origin": "https://evil.invalid"})[0] == 403
        assert _query(port, "ASK {}", origin="null")[0] == 403
        assert _query(port, "ASK {}", origin="https://evil.invalid")[0] == 403
        assert _query(port, "ASK {}", origin=f"http://localhost:{port}")[0] == 403
        assert _request(port, "POST", "/api/query", body="{}",
                        headers={"Content-Type": "application/json"})[0] == 403
        origin = {"Origin": f"http://127.0.0.1:{port}"}
        assert _request(port, "POST", "/api/query", headers=origin, body="{}")[0] == 415
        assert _request(port, "POST", "/api/query", body="[]",
                        headers={**origin, "Content-Type": "application/json"})[0] == 400
        assert _request(port, "GET", "/", headers={"Host": f"localhost:{port}"})[0] == 200


def test_panel_never_exposes_native_launch_token():
    with _panel(web_url="http://127.0.0.1:8123/?token=do-not-show") as port:
        status, _, body = _request(port, "GET", "/api/state")
        assert status == 200 and json.loads(body)["webUrl"] is None
        assert b"do-not-show" not in body


def test_custom_ttl_is_only_visible_graph_and_path_stays_private(tmp_path):
    ttl = tmp_path / "secret-path.ttl"
    ttl.write_text("""
        @prefix owl: <http://www.w3.org/2002/07/owl#> .
        <urn:demo:Selected> a owl:Class .
    """, encoding="utf-8")
    with _panel(web_url="https://example.invalid", ttl_path=ttl) as port:
        status, _, body = _request(port, "GET", "/api/state")
        state = json.loads(body)
        assert status == 200 and state["graph"]["source"] == "local"
        assert state["webUrl"] is None
        assert b"secret-path" not in body
        assert [x["iri"] for x in state["schema"]["classes"]] == ["urn:demo:Selected"]
        assert _query(port, "ASK { <urn:demo:Selected> a owl:Class }")[2]["boolean"] is True
        assert _query(port, "ASK { ent:Customer_Beta a ent:Customer }")[2]["boolean"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is optional for browser JS behavior tests")
def test_language_switch_updates_panel_and_localized_schema(tmp_path):
    path = tmp_path / "app.js"
    path.write_text(files("intellectual_system").joinpath("web_assets", "app.js").read_text(encoding="utf-8"),
                    encoding="utf-8")
    script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
class Element {
  constructor() { this.children = []; this.attributes = {}; this.events = {}; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(event, callback) { this.events[event] = callback; }
  setAttribute(name, value) { this.attributes[name] = value; }
  focus() {}
}
const ids = {};
const byId = (id) => ids[id] ??= new Element();
const heading = Object.assign(new Element(), {dataset: {text: "title"}});
const buttons = ["en", "ru"].map((language) => Object.assign(new Element(), {dataset: {language}}));
const document = {
  documentElement: {},
  getElementById: byId,
  createElement: () => new Element(),
  querySelectorAll: (selector) => selector === "[data-text]" ? [heading] : buttons,
};
const data = {
  graph: {source: "demo", status: "connected"},
  schema: {classes: [{iri: "urn:fixture:Class", labels: [
    {language: "en", value: "class"}, {language: "ru", value: "класс"}
  ]}], properties: []},
  sampleQuery: "ASK {}",
  webUrl: null,
};
const state = {saved: null};
const storage = {getItem: () => state.saved, setItem: (_, value) => state.saved = value};
const fetch = () => Promise.resolve({ok: true, json: () => Promise.resolve(data)});
vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"),
  {document, navigator: {language: "en-GB"}, localStorage: storage, fetch});
setImmediate(() => {
  const sub = () => byId("schema").children[0].children[1].children[0].children[0].textContent;
  assert.equal(heading.textContent, "Ontologies");
  assert.equal(sub(), "class");
  buttons[1].events.click();
  assert.equal(document.documentElement.lang, "ru");
  assert.equal(document.title, "Онтологии · DSH Web");
  assert.equal(heading.textContent, "Онтологии");
  assert.equal(sub(), "класс");
  assert.equal(state.saved, "ru");
  assert.equal(buttons[1].attributes["aria-pressed"], "true");
  assert.equal(byId("sparql").value, "ASK {}");
  buttons[0].events.click();
  assert.equal(sub(), "class");
});
"""
    subprocess.run(["node", "-e", script, str(path)], check=True, timeout=5)
