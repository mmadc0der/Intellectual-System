"""Five ontology tools exposed on the Model Context Protocol over stdio."""

import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from intellectual_system.ontology import Explanation, Ontology, ResultSet, SchemaFragment, ValidationReport

mcp = FastMCP("intellectual-system-ontology")
# The launcher selects one trusted local graph for both the panel and native tools.
_selected = os.environ.get("ISYS_ONTOLOGY_TTL")
ontology = Ontology(ttl_path=Path(_selected) if _selected else None)


@mcp.tool()
def query_ontology(sparql: str) -> ResultSet:
    """Run read-only SPARQL SELECT or ASK on the loaded local ontology."""
    return ontology.query_ontology(sparql)


@mcp.tool()
def get_schema(context: str) -> SchemaFragment:
    """Get schema for 'all', a class, entity, property, or EN/RU label."""
    return ontology.get_schema(context)


@mcp.tool()
def check_business_rule(rule_id: str, context: dict) -> ValidationReport:
    """Check a named rule. high_risk takes {shipment: IRI, threshold: number}."""
    return ontology.check_business_rule(rule_id, context)


@mcp.tool()
def explain_relationship(subject: str, predicate: str, object: str) -> Explanation:
    """Explain an asserted or subclass-inferred RDF triple."""
    return ontology.explain_relationship(subject, predicate, object)


@mcp.tool()
def resolve_entity(mention: str) -> list[str]:
    """Resolve an English or Russian entity label (e.g. VIP customer / VIP-клиент)."""
    return ontology.resolve_entity(mention)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
