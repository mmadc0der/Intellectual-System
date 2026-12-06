import json

import pytest

from intellectual_system.ontology import ENT, Ontology


@pytest.fixture(scope="module")
def ontology():
    return Ontology()


def test_paper_query_returns_high_risk_vip_rows_including_subtier(ontology):
    result = ontology.query_ontology("""
        PREFIX ent: <https://example.com/ontology#>
        SELECT ?customerName ?shipment ?riskScore WHERE {
            ?customer a ent:VIPTier ; ent:name ?customerName .
            ?order ent:placedBy ?customer .
            ?shipment ent:partOfOrder ?order ; ent:risk_score ?riskScore .
            FILTER(?riskScore > 0.7)
        }
        ORDER BY DESC(?riskScore)
    """)
    assert result["kind"] == "select"
    assert result["variables"] == ["customerName", "shipment", "riskScore"]
    assert [(row["customerName"]["value"], row["shipment"]["value"]) for row in result["rows"]] == [
        ("Beta Freight", str(ENT.Shipment_003)),
        ("Alpha Logistics", str(ENT.Shipment_001)),
    ]
    assert result["rows"][0]["riskScore"]["datatype"].endswith("#decimal")
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_empty_false_and_invalid_are_distinct(ontology):
    assert ontology.query_ontology("ASK { ent:Customer_Beta a ent:Customer }")["boolean"] is True
    assert ontology.query_ontology("ASK { ent:Customer_Gamma a ent:VIPTier }")["boolean"] is False
    result = ontology.query_ontology("SELECT ?x WHERE { ?x a ent:Missing }")
    assert result["kind"] == "select" and result["rows"] == [] and result["error"] is None
    assert ontology.query_ontology("SELECT * WHERE {}")["rows"] == [{}]
    assert ontology.query_ontology("not a query")["error"]["code"] == "invalid_query"


@pytest.mark.parametrize("query", [
    "SELECT * FROM <file:///not-a-source.ttl> WHERE { ?s ?p ?o }",
    "ASK FROM NAMED <https://example.invalid/ontology> { ?s ?p ?o }",
    "ASK { SERVICE SILENT <https://example.invalid/sparql> { ?s ?p ?o } }",
    "ASK { FILTER EXISTS { SERVICE <urn:forbidden> { ?s ?p ?o } } }",
    "SELECT * WHERE { { SELECT * WHERE { SERVICE <urn:forbidden> { ?s ?p ?o } } } }",
    "SELECT * WHERE { GRAPH <urn:forbidden> { ?s ?p ?o } }",
    "PREFIX x: <urn:x:> INSERT DATA { x:s x:p x:o }",
    "LOAD <https://example.invalid/file.ttl>",
    "DESCRIBE <urn:x:a>",
    "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }",
])
def test_query_policy_blocks_unsafe_grammar(ontology, query):
    assert ontology.query_ontology(query)["error"]["code"] == "query_not_allowed"


def test_restricted_words_in_literals_and_comments_are_valid(ontology):
    result = ontology.query_ontology(
        '# SERVICE here is a comment\nSELECT ("FROM LOAD SERVICE"@en AS ?value) WHERE {}'
    )
    assert result["rows"] == [{"value": {"type": "literal", "value": "FROM LOAD SERVICE", "language": "en"}}]


def test_query_caps():
    result = Ontology(max_rows=2).query_ontology("SELECT ?s WHERE { ?s a ent:Shipment } ORDER BY ?s")
    assert len(result["rows"]) == 2 and result["truncated"]
    result = Ontology(max_rows=2).query_ontology("SELECT ?s WHERE { ?s a ent:Shipment } LIMIT 2")
    assert len(result["rows"]) == 2 and not result["truncated"]
    assert Ontology(timeout_seconds=0.001).query_ontology("ASK {}")["error"]["code"] == "timeout"
    assert Ontology().query_ontology("ASK {} #" + "ї" * 10_000)["error"]["code"] == "query_too_large"
    amplified = Ontology().query_ontology(f'SELECT (REPLACE("{"x" * 1000}", ".", "{"x" * 600}") AS ?big) WHERE {{}}')
    assert amplified["kind"] == "select" and amplified["rows"] == [] and amplified["truncated"]


def test_schema_has_bilingual_metadata(ontology):
    result = ontology.get_schema("VIP-клиент")
    by_id = {entry["iri"]: entry for entry in result["classes"]}
    assert by_id[str(ENT.VIPTier)]["superclasses"] == [str(ENT.Customer)]
    assert {label["language"] for label in by_id[str(ENT.VIPTier)]["labels"]} == {"ru", "en"}
    assert str(ENT.name) in {entry["iri"] for entry in result["properties"]}
    assert ontology.get_schema("unknown class")["classes"] == []


def test_rule_strict_threshold_and_unknown_score(ontology):
    assert ontology.check_business_rule("high_risk", {"shipment": str(ENT.Shipment_001), "threshold": 0.7})["passed"] is True
    assert ontology.check_business_rule("high_risk", {"shipment": "ent:Shipment_002", "threshold": 0.7})["passed"] is False
    for context in (
        {"shipment": str(ENT.Shipment_006), "threshold": 0.7},
        {"shipment": str(ENT.Order_Alpha), "threshold": 0.7},
        {"shipment": str(ENT.Shipment_001), "threshold": True},
        {"shipment": str(ENT.Shipment_001), "threshold": float("nan")},
        {"shipment": str(ENT.Shipment_001)},
    ):
        result = ontology.check_business_rule("high_risk", context)
        assert result["status"] == "error" and result["passed"] is None
    assert ontology.check_business_rule("unknown", {})["status"] == "error"


def test_explanation_reuses_explicit_facts(ontology):
    asserted = ontology.explain_relationship("ent:Order_Alpha", "ent:placedBy", "ent:Customer_Alpha")
    assert asserted["status"] == "asserted" and len(asserted["evidence"]) == 1
    inferred = ontology.explain_relationship("ent:Customer_Beta", "rdf:type", "ent:Customer")
    assert inferred["status"] == "inferred"
    assert [t["object"] for t in inferred["evidence"]] == [
        str(ENT.PlatinumTier), str(ENT.VIPTier), str(ENT.Customer),
    ]
    assert ontology.explain_relationship("ent:PlatinumTier", "rdfs:subClassOf", "ent:Customer")["status"] == "inferred"
    assert ontology.explain_relationship("ent:Customer_Gamma", "rdf:type", "ent:VIPTier")["status"] == "not_found"
    assert ontology.explain_relationship("not an iri", "rdf:type", "ent:Customer")["status"] == "error"


def test_entity_exact_fuzzy_and_no_match(ontology):
    assert ontology.resolve_entity(" ВИП-клиент ") == [str(ENT.VIPTier)]
    assert ontology.resolve_entity(" VIP   customer ") == [str(ENT.VIPTier)]
    assert ontology.resolve_entity("ent:VIPTier") == [str(ENT.VIPTier)]
    assert ontology.resolve_entity("отгрузки") == [str(ENT.Shipment)]
    assert ontology.resolve_entity_scored("  VIP-клиен  ", threshold=1) == []
    result = ontology.resolve_entity_scored("VIP-клиен")
    assert result[0]["iri"] == str(ENT.VIPTier) and 0.75 < result[0]["score"] < 1
    assert ontology.resolve_entity("snowboarding") == []
