# Intellectual System

[Русская версия](README.ru.md)

A small research prototype for answering questions against a synthetic corporate RDF graph. The ontology remains the source of facts. A DeepSeek Harness root agent coordinates; a dedicated child resolves terms, consults the schema and queries the graph through five local MCP tools.

## Start offline

Python 3.12 and [uv](https://docs.astral.sh/uv/) are enough. From the repository root:

~~~sh
uv sync --locked
uv run --locked pytest
uv run --locked isys-eval --mode reference --out results/reference.json
uv run --locked isys-eval --mode grounding --out results/grounding.json
~~~

The reference run checks hand-written SPARQL against ten small RU/EN cases. The grounding run compares lexical score thresholds on eight labeled mentions. Neither run calls a model.

## Native Web UI and Ontologies panel

Run `uv sync --locked --extra dsh`, then `uv run --locked --extra dsh isys-web`. Open **Ontologies** from native DSH’s left navigation or chat header for graph status, schema preview and read-only SPARQL. No model key is needed for these controls; the separate local panel is still available as a fallback. See the [Web quickstart](docs/web.md).

## Run with DeepSeek Harness

~~~sh
uv sync --locked --extra dsh
# Set DEEPSEEK_API_KEY in this shell if using a hosted endpoint.
# PowerShell example for a local endpoint compatible with /v1/messages:
# $env:DEEPSEEK_BASE_URL = "http://127.0.0.1:8000/v1"
# $env:DEEPSEEK_API_KEY = "local-placeholder"  # only if the local gateway ignores auth
uv run --locked --extra dsh isys-dsh "Which VIP shipments have risk above 0.7?"
uv run --locked --extra dsh isys-eval --mode dsh --out results/dsh.json --raw-out results/replies.json
~~~

The optional SDK is pinned to 0.2.3a3 and includes the vendor runtime. It loads a minimal profile with no shell or file tools; the ontology MCP server is available only in the native child scope. Scope is not an OS sandbox. The local integration test uses a scripted loopback provider, not a live model.

Use your own endpoint and model with `--base-url` and `--model`. The pinned DeepSeek profile uses the Messages API for the default model. An endpoint exposing only OpenAI Chat Completions is not a drop-in replacement. If using a hosted endpoint, the question, tool descriptions and relevant synthetic results may be sent to that provider. Do not send employee, customer or manuscript data to an unapproved endpoint. No live model run is needed for the offline checks. Structured shipment answers are checked against query results; this does not prove that the model wrote the semantically correct query.

## MCP operations

| Tool | Purpose |
| --- | --- |
| `resolve_entity` | Map an English or Russian mention to candidate IRIs. |
| `get_schema` | Inspect classes and properties before writing SPARQL. |
| `query_ontology` | Run a bounded, local, read-only SELECT or ASK. |
| `check_business_rule` | Check the named synthetic shipment risk rule. |
| `explain_relationship` | Check a triple and return available evidence. |

Launch the standalone stdio server with `uv run --locked isys-mcp`. Do not expose this prototype as a shared corporate endpoint. It has no production authentication or tenant isolation.

**Scope:** This release tests a schema-grounded workflow and an external lexical filter. It does not measure a transformer's attention, establish an equivalence between QKV and RDF triples, or claim a full OWL reasoner.
