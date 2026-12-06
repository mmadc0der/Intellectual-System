"""Local SPARQL and named RDFS subclass inference for five ontology tools."""

from __future__ import annotations

from collections import defaultdict, deque
from decimal import Decimal
from difflib import SequenceMatcher
from importlib.resources import files
from itertools import islice
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from typing import Literal as Choice, NotRequired, TypedDict

from pyparsing import ParseBaseException, ParseResults
from rdflib import BNode, Graph, Literal, Namespace, OWL, RDF, RDFS, SKOS, URIRef
from rdflib.plugins.sparql.algebra import translateQuery
from rdflib.plugins.sparql.parser import parseQuery, parseUpdate
from rdflib.plugins.sparql.parserutils import CompValue

ENT = Namespace("https://example.com/ontology#")
QUERY_LIMIT_BYTES = 16_384
DEFAULT_MAX_ROWS = 100
DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_RESULT_ROW_BYTES = 512_000
_NAMED_PROPERTY_TYPES = (RDF.Property, OWL.DatatypeProperty, OWL.ObjectProperty, OWL.AnnotationProperty)
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[^\s<>]+$")
_WORDS = re.compile(r"\W+|_", re.UNICODE)


class ErrorInfo(TypedDict):
    code: str
    message: str


class RDFTerm(TypedDict):
    type: Choice["uri", "literal", "bnode"]
    value: str
    datatype: NotRequired[str]
    language: NotRequired[str]


class ResultSet(TypedDict):
    kind: Choice["select", "ask", "error"]
    variables: list[str]
    rows: list[dict[str, RDFTerm]]
    boolean: bool | None
    truncated: bool
    error: ErrorInfo | None


class ClassInfo(TypedDict):
    iri: str
    labels: list[RDFTerm]
    superclasses: list[str]


class PropertyInfo(TypedDict):
    iri: str
    labels: list[RDFTerm]
    domains: list[str]
    ranges: list[str]


class SchemaFragment(TypedDict):
    context: str
    classes: list[ClassInfo]
    properties: list[PropertyInfo]


class ValidationReport(TypedDict):
    rule_id: str
    status: Choice["pass", "fail", "error"]
    passed: bool | None
    facts: dict[str, str | float]
    message: str


class Triple(TypedDict):
    subject: str
    predicate: str
    object: str


class Explanation(TypedDict):
    subject: str
    predicate: str
    object: str
    status: Choice["asserted", "inferred", "not_found", "error"]
    evidence: list[Triple]
    message: str


class EntityMatch(TypedDict):
    iri: str
    score: float


def _result(
    kind: Choice["select", "ask", "error"],
    variables: list[str] | None = None,
    rows: list[dict[str, RDFTerm]] | None = None,
    boolean: bool | None = None,
    truncated: bool = False,
    error: ErrorInfo | None = None,
) -> ResultSet:
    return {"kind": kind, "variables": variables or [], "rows": rows or [],
            "boolean": boolean, "truncated": truncated, "error": error}


def _error(code: str, message: str) -> ResultSet:
    return _result("error", error={"code": code, "message": message})


def _term(value: URIRef | Literal | BNode) -> RDFTerm:
    if isinstance(value, URIRef):
        return {"type": "uri", "value": str(value)}
    if isinstance(value, BNode):
        return {"type": "bnode", "value": str(value)}
    result: RDFTerm = {"type": "literal", "value": str(value)}
    if value.language:
        result["language"] = value.language
    if value.datatype:
        result["datatype"] = str(value.datatype)
    return result


def _parse_nodes(root: object):
    """Walk structures produced by RDFLib's SPARQL parser, not raw strings."""
    stack = [root]
    while stack:
        current = stack.pop()
        if isinstance(current, CompValue):
            yield current.name
            stack.extend(current.values())
        elif isinstance(current, (ParseResults, list, tuple)):
            stack.extend(current)


def _evaluate(sparql: str, graph: Graph, max_rows: int) -> ResultSet:
    try:
        tree = parseQuery(sparql)
    except ParseBaseException as exc:
        # Parse but never evaluate updates, including ones with a PREFIX/BASE prologue.
        try:
            update = parseUpdate(sparql)
        except ParseBaseException:
            pass
        else:
            if update.get("request"):
                return _error("query_not_allowed", "SPARQL updates are not allowed.")
        return _error("invalid_query", f"Invalid SPARQL at line {exc.lineno}, column {exc.col}.")
    if tree[1].name not in {"SelectQuery", "AskQuery"}:
        return _error("query_not_allowed", "Only SELECT and ASK queries are allowed.")
    blocked = {"ServiceGraphPattern", "DatasetClause", "GraphGraphPattern"}
    if blocked.intersection(_parse_nodes(tree)):
        return _error("query_not_allowed", "SERVICE, FROM, FROM NAMED and GRAPH are not allowed.")
    try:
        result = graph.query(translateQuery(tree, initNs=dict(graph.namespaces())))
        if result.type == "ASK":
            return _result("ask", boolean=bool(result.askAnswer))
        variables = [str(x) for x in result.vars or []]
        rows = []
        # Iterable bindings are lazy; the public bindings property materializes all.
        # Also, RDFLib's Result.__iter__ drops the valid empty solution of SELECT over {}.
        solutions = result._genbindings if result._genbindings is not None else iter(result.bindings or [])
        row_bytes = 0
        for binding in islice(solutions, max_rows + 1):
            if len(rows) == max_rows:
                return _result("select", variables, rows, truncated=True)
            row = {str(var): _term(term) for var, term in binding.items() if term is not None}
            # Cheap bound before JSON encoding a potentially large computed literal.
            if sum(len(term["value"]) for term in row.values()) > MAX_RESULT_ROW_BYTES:
                return _result("select", variables, rows, truncated=True)
            row_bytes += len(json.dumps(row, ensure_ascii=True))
            if row_bytes > MAX_RESULT_ROW_BYTES:
                return _result("select", variables, rows, truncated=True)
            rows.append(row)
        return _result("select", variables, rows)
    except Exception as exc:
        return _error("query_error", f"SPARQL could not be evaluated ({type(exc).__name__}).")


def _worker() -> None:
    """Private subprocess entry point; all data is supplied via stdin."""
    payload = json.load(sys.stdin)
    graph = Graph()
    graph.parse(data=payload["triples"], format="nt")
    for prefix, uri in payload["namespaces"]:
        graph.bind(prefix, Namespace(uri))
    print(json.dumps(_evaluate(payload["query"], graph, payload["max_rows"]), ensure_ascii=True))


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(_WORDS.sub(" ", value).split())


def _local_name(iri: str) -> str:
    return iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def _triple(subject: URIRef, predicate: URIRef, obj: URIRef) -> Triple:
    return {"subject": str(subject), "predicate": str(predicate), "object": str(obj)}


class Ontology:
    """Trusted local Turtle and transitive named subclass/type inheritance only."""

    def __init__(
        self,
        *,
        ttl_path: str | Path | None = None,
        max_rows: int = DEFAULT_MAX_ROWS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
            raise ValueError("max_rows must be a positive integer")
        if not 0 < timeout_seconds < float("inf"):
            raise ValueError("timeout_seconds must be finite and positive")
        self.max_rows = max_rows
        self.timeout_seconds = timeout_seconds
        self._asserted = Graph()
        resource = Path(ttl_path) if ttl_path is not None else files("intellectual_system").joinpath("data", "corporate.ttl")
        self._asserted.parse(data=resource.read_text(encoding="utf-8"), format="turtle")
        self._asserted.bind("ent", ENT)
        self._parents: dict[URIRef, set[URIRef]] = defaultdict(set)
        for child, parent in self._asserted.subject_objects(RDFS.subClassOf):
            if isinstance(child, URIRef) and isinstance(parent, URIRef):
                self._parents[child].add(parent)
        self._classes = set(self._parents) | set().union(*self._parents.values())
        self._classes.update(
            subject for kind in (RDFS.Class, OWL.Class)
            for subject in self._asserted.subjects(RDF.type, kind)
            if isinstance(subject, URIRef)
        )
        self._properties = {
            subject for kind in _NAMED_PROPERTY_TYPES
            for subject in self._asserted.subjects(RDF.type, kind)
            if isinstance(subject, URIRef)
        }
        for relation in (RDFS.domain, RDFS.range):
            self._properties.update(subject for subject in self._asserted.subjects(relation)
                                    if isinstance(subject, URIRef))
        self._resources = self._classes | self._properties | {
            x for x in self._asserted.subjects() if isinstance(x, URIRef)
        }
        self._iri_by_text = {str(x): x for x in self._resources}
        self._aliases = self._make_aliases()
        self._entailed = self._subclass_closure()
        self._query_data = {
            "triples": self._entailed.serialize(format="nt"),
            "namespaces": list(self._asserted.namespaces()),
        }

    def _ancestors(self, start: URIRef) -> set[URIRef]:
        seen: set[URIRef] = set()
        queue = deque(self._parents.get(start, ()))
        while queue:
            node = queue.popleft()
            if node not in seen:
                seen.add(node)
                queue.extend(self._parents.get(node, ()))
        return seen

    def _subclass_closure(self) -> Graph:
        entailed = Graph()
        for triple in self._asserted:
            entailed.add(triple)
        ancestors = {node: self._ancestors(node) for node in self._parents}
        for child, parents in ancestors.items():
            for parent in parents:
                entailed.add((child, RDFS.subClassOf, parent))
        for subject, kind in self._asserted.subject_objects(RDF.type):
            for parent in ancestors.get(kind, ()):
                entailed.add((subject, RDF.type, parent))
        return entailed

    def _make_aliases(self) -> dict[str, set[URIRef]]:
        aliases: dict[str, set[URIRef]] = defaultdict(set)
        for resource in self._resources:
            local = _local_name(str(resource))
            split_local = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local)
            for label in (local, split_local):
                if key := _normalize(label):
                    aliases[key].add(resource)
            for predicate in (RDFS.label, SKOS.altLabel):
                for label in self._asserted.objects(resource, predicate):
                    if isinstance(label, Literal) and (label.language or "").split("-")[0] in {"", "ru", "en"}:
                        if key := _normalize(str(label)):
                            aliases[key].add(resource)
        return aliases

    def query_ontology(self, sparql: str) -> ResultSet:
        """Run local SELECT/ASK; timeout covers worker parsing, evaluation and output."""
        if not isinstance(sparql, str) or not sparql.strip():
            return _error("invalid_query", "A nonempty SPARQL string is required.")
        if len(sparql.encode("utf-8", errors="surrogatepass")) > QUERY_LIMIT_BYTES:
            return _error("query_too_large", f"Queries are limited to {QUERY_LIMIT_BYTES} UTF-8 bytes.")
        request = {**self._query_data, "query": sparql, "max_rows": self.max_rows}
        try:
            process = subprocess.run(
                [sys.executable, "-c", "from intellectual_system.ontology import _worker; _worker()"],
                input=json.dumps(request), encoding="utf-8", capture_output=True,
                timeout=self.timeout_seconds, check=False,
            )
        except subprocess.TimeoutExpired:
            return _error("timeout", "The local SPARQL query exceeded its time limit.")
        except OSError:
            return _error("worker_error", "The local SPARQL worker could not start.")
        if process.returncode:
            return _error("worker_error", "The local SPARQL worker could not complete.")
        try:
            return json.loads(process.stdout)
        except json.JSONDecodeError:
            return _error("worker_error", "The local SPARQL worker returned an invalid response.")

    def _labels(self, iri: URIRef) -> list[RDFTerm]:
        labels = (label for label in self._asserted.objects(iri, RDFS.label) if isinstance(label, Literal))
        return [_term(label) for label in sorted(labels, key=lambda x: (x.language or "", str(x)))]

    def _expand_iri(self, value: str) -> URIRef | None:
        if not isinstance(value, str):
            return None
        value = value.strip()
        if value in self._iri_by_text:
            return self._iri_by_text[value]
        prefix, sep, suffix = value.partition(":")
        if sep and suffix:
            namespaces = dict(self._asserted.namespaces())
            if prefix in namespaces and not suffix.startswith("//"):
                value = str(namespaces[prefix]) + suffix
        return URIRef(value) if _SCHEME.fullmatch(value) else None

    def graph_labels(self) -> list[RDFTerm]:
        """Display metadata for a graph with one declared ontology, without its filesystem path."""
        declarations = list(self._asserted.subjects(RDF.type, OWL.Ontology, unique=True))
        if len(declarations) != 1 or not isinstance(declarations[0], URIRef):
            return []
        return self._labels(declarations[0])

    def get_schema(self, context: str) -> SchemaFragment:
        """Return the full schema for 'all', or a connected named class fragment."""
        key = _normalize(context)
        if key in {"", "all", "corporate", "ontology", "schema"}:
            classes, properties = self._classes, self._properties
        else:
            identified = set(self._aliases.get(key, ()))
            iri = self._expand_iri(context)
            if iri in self._resources:
                identified.add(iri)
            selected = {
                node for resource in identified
                for node in (resource, *self._asserted.objects(resource, RDF.type))
                if node in self._classes
            }
            properties = identified & self._properties
            for prop in properties:
                for predicate in (RDFS.domain, RDFS.range):
                    selected.update(x for x in self._asserted.objects(prop, predicate) if x in self._classes)
            classes = selected | set().union(*(self._ancestors(x) for x in selected))
            classes |= {x for x in self._classes if self._ancestors(x) & selected}
            properties |= {
                prop for prop in self._properties
                if any(term in classes for predicate in (RDFS.domain, RDFS.range)
                       for term in self._asserted.objects(prop, predicate))
            }
        return {
            "context": context,
            "classes": [
                {"iri": str(iri), "labels": self._labels(iri),
                 "superclasses": sorted(str(parent) for parent in self._parents.get(iri, ()))}
                for iri in sorted(classes)
            ],
            "properties": [
                {"iri": str(iri), "labels": self._labels(iri),
                 "domains": sorted(str(node) for node in self._asserted.objects(iri, RDFS.domain)),
                 "ranges": sorted(str(node) for node in self._asserted.objects(iri, RDFS.range))}
                for iri in sorted(properties)
            ],
        }

    def check_business_rule(self, rule_id: str, context: dict) -> ValidationReport:
        """Evaluate high_risk as risk_score > threshold, not >=."""
        facts: dict[str, str | float] = {}

        def error(message: str) -> ValidationReport:
            return {"rule_id": rule_id, "status": "error", "passed": None, "facts": facts, "message": message}

        if rule_id != "high_risk":
            return error("Unknown business rule.")
        if not isinstance(context, dict) or set(context) != {"shipment", "threshold"}:
            return error("Context must contain shipment and threshold.")
        shipment = self._expand_iri(context["shipment"])
        if shipment is None or (shipment, RDF.type, ENT.Shipment) not in self._entailed:
            return error("shipment must identify a known Shipment.")
        facts["shipment"] = str(shipment)
        threshold = context["threshold"]
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            return error("threshold must be a number in [0, 1].")
        if not 0 <= threshold <= 1:
            return error("threshold must be a finite number in [0, 1].")
        facts["threshold"] = float(threshold)
        scores = list(self._asserted.objects(shipment, ENT.risk_score))
        if len(scores) != 1 or not isinstance(scores[0], Literal):
            return error("Shipment must have exactly one numeric risk_score.")
        numeric = scores[0].toPython()
        if isinstance(numeric, bool) or not isinstance(numeric, (int, float, Decimal)):
            return error("risk_score must be a numeric RDF literal.")
        score = Decimal(str(numeric))
        if not score.is_finite() or not 0 <= score <= 1:
            return error("risk_score must be a finite number in [0, 1].")
        facts["risk_score"] = float(score)
        passed = score > Decimal(str(threshold))
        return {
            "rule_id": rule_id, "status": "pass" if passed else "fail", "passed": passed,
            "facts": facts, "message": "risk_score > threshold" if passed else "risk_score <= threshold",
        }

    def _parents_path(self, start: URIRef, target: URIRef) -> list[Triple] | None:
        queue = deque([(start, [])])
        seen = set()
        while queue:
            node, path = queue.popleft()
            if node == target and path:
                return path
            if node not in seen:
                seen.add(node)
                for parent in sorted(self._parents.get(node, ())):
                    queue.append((parent, [*path, _triple(node, RDFS.subClassOf, parent)]))
        return None

    def explain_relationship(self, subject: str, predicate: str, object: str) -> Explanation:
        """Return an asserted fact or the explicit triples supporting an inference."""
        s, p, o = (self._expand_iri(x) for x in (subject, predicate, object))
        base = {"subject": str(s) if s else subject, "predicate": str(p) if p else predicate,
                "object": str(o) if o else object}
        if s is None or p is None or o is None:
            return {**base, "status": "error", "evidence": [], "message": "Expected three absolute IRIs or known prefixed names."}
        if (s, p, o) in self._asserted:
            return {**base, "status": "asserted", "evidence": [_triple(s, p, o)],
                    "message": "The triple is asserted in the local ontology graph."}
        evidence = None
        if p == RDFS.subClassOf:
            evidence = self._parents_path(s, o)
        elif p == RDF.type:
            candidates = []
            for cls in self._asserted.objects(s, RDF.type):
                if isinstance(cls, URIRef) and (path := self._parents_path(cls, o)):
                    candidates.append([_triple(s, RDF.type, cls), *path])
            if candidates:
                evidence = min(candidates, key=lambda path: (len(path), tuple(x["object"] for x in path)))
        if evidence:
            return {**base, "status": "inferred", "evidence": evidence,
                    "message": "The triple follows from named RDFS subclass statements."}
        return {**base, "status": "not_found", "evidence": [],
                "message": "Not asserted or entailed by the supported subclass rules."}

    def resolve_entity_scored(self, mention: str, threshold: float = 0.75) -> list[EntityMatch]:
        """Rank IRIs and EN/RU aliases by normalized SequenceMatcher ratio."""
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be between 0 and 1")
        value = mention.strip()
        if not value or len(value) > 160:
            return []
        iri = self._expand_iri(value)
        if iri in self._resources:
            return [{"iri": str(iri), "score": 1.0}]
        key = _normalize(value)
        if key in self._aliases:
            return [{"iri": str(iri), "score": 1.0} for iri in sorted(self._aliases[key])]
        if iri is not None or len(key) < 4:
            return []
        scores: dict[URIRef, float] = {}
        for label, resources in self._aliases.items():
            score = SequenceMatcher(None, key, label, autojunk=False).ratio()
            if score >= threshold:
                for resource in resources:
                    scores[resource] = max(score, scores.get(resource, 0))
        return [{"iri": str(iri), "score": scores[iri]}
                for iri in sorted(scores, key=lambda item: (-scores[item], str(item)))]

    def resolve_entity(self, mention: str) -> list[str]:
        """Return exact or near-best local matches, without online lookup."""
        matches = self.resolve_entity_scored(mention)
        if not matches:
            return []
        best = matches[0]["score"]
        return [match["iri"] for match in matches if match["score"] >= best - 0.04][:5]
