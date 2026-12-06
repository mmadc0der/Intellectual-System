"""Loopback-only ontology panel for the companion to the native DSH Web UI."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from intellectual_system.ontology import Ontology, QUERY_LIMIT_BYTES

_BODY_LIMIT = 8 * QUERY_LIMIT_BYTES
_SCHEMA_QUERY = """PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?class ?label WHERE {
  ?class a ?kind .
  VALUES ?kind { owl:Class rdfs:Class }
  OPTIONAL { ?class rdfs:label ?label }
}
ORDER BY ?class ?label
LIMIT 12"""
_DEMO_QUERY = """PREFIX ent: <https://example.com/ontology#>
SELECT ?id ?risk WHERE {
  ?customer a ent:VIPTier .
  ?order ent:placedBy ?customer .
  ?shipment ent:partOfOrder ?order ;
            ent:shipmentId ?id ; ent:risk_score ?risk .
  FILTER (?risk > 0.7)
}
ORDER BY ?id"""
_ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def _native_link(url: str) -> str | None:
    if not url or any(ord(char) < 33 or ord(char) == 127 for char in url) or "\\" in url:
        return None
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parts.username is not None or parts.password is not None
            or not parts.port or parts.query or parts.fragment
        ):
            return None
    except ValueError:
        return None
    return url


def make_server(port: int, web_url: str, *, ttl_path: str | Path | None = None) -> ThreadingHTTPServer:
    """Load one trusted Turtle graph and serve its read-only UI at 127.0.0.1.

    A non-loopback or incomplete native DSH Web URL is ignored. No upload,
    arbitrary asset path, server-side URL fetch, CORS or public binding exists.
    """
    ontology = Ontology(ttl_path=ttl_path)
    schema = ontology.get_schema("all")
    state = {
        "graph": {
            "source": "demo" if ttl_path is None else "local",
            "status": "connected",
            "labels": ontology.graph_labels(),
        },
        "schema": schema,
        "sampleQuery": _DEMO_QUERY if ttl_path is None else _SCHEMA_QUERY,
        "webUrl": _native_link(web_url),
    }
    directory = files("intellectual_system").joinpath("web_assets")
    assets = {route: (directory.joinpath(name).read_bytes(), content_type)
              for route, (name, content_type) in _ASSETS.items()}
    active_queries = BoundedSemaphore(2)

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(8)
            super().setup()

        def log_message(self, format: str, *args: object) -> None:
            # Keep SPARQL and browser traffic out of the parent CLI output.
            pass

        def _reply(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def _json(self, status: HTTPStatus, value: object) -> None:
            body = json.dumps(value, ensure_ascii=True).encode("utf-8")
            self._reply(status, body, "application/json; charset=utf-8")

        def _permitted(self, *, post: bool = False) -> bool:
            port = self.server.server_address[1]
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "").lower()
            if (
                len(self.headers.get_all("Host", [])) != 1
                or len(self.headers.get_all("Origin", [])) > 1
                or host not in hosts
                or (origin is not None and origin != f"http://{host}")
                or (post and origin is None)
            ):
                self._json(HTTPStatus.FORBIDDEN, {"error": "origin_denied"})
                return False
            return True

        def do_GET(self) -> None:
            if not self._permitted():
                return
            if self.path == "/api/state":
                self._json(HTTPStatus.OK, state)
            elif self.path in assets:
                body, content_type = assets[self.path]
                self._reply(HTTPStatus.OK, body, content_type)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        do_HEAD = do_GET

        def do_POST(self) -> None:
            if not self._permitted(post=True):
                return
            if self.path != "/api/query":
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            if self.headers.get_content_type() != "application/json":
                self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected_json"})
                return
            length = self.headers.get("Content-Length", "")
            if (
                self.headers.get("Transfer-Encoding") is not None
                or len(self.headers.get_all("Content-Length", [])) != 1
                or not length.isascii() or not length.isdecimal() or len(length) > 10
            ):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid_body"})
                return
            if int(length) > _BODY_LIMIT:
                self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "query_too_large"})
                return
            try:
                payload = json.loads(self.rfile.read(int(length)))
            except (ValueError, RecursionError, TimeoutError):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid_body"})
                return
            if not isinstance(payload, dict) or set(payload) != {"sparql"} or not isinstance(payload["sparql"], str):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "invalid_body"})
                return
            if not active_queries.acquire(blocking=False):
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "busy"})
                return
            try:
                result = ontology.query_ontology(payload["sparql"])
            finally:
                active_queries.release()
            self._json(HTTPStatus.OK, result)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
