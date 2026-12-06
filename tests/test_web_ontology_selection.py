from __future__ import annotations

import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_native_mcp_uses_selected_local_graph(tmp_path):
    graph = tmp_path / "custom corpus.ttl"
    graph.write_text(
        '@prefix ex: <urn:web-demo:> .\n'
        '@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n'
        'ex:works ex:status "ready" .\n'
        'ex:works rdfs:label "Проверка"@ru .\n',
        encoding="utf-8",
    )

    async def verify():
        options = StdioServerParameters(
            command=sys.executable,
            args=["-m", "intellectual_system.mcp_server"],
            env={"ISYS_ONTOLOGY_TTL": str(graph)},
        )
        async with asyncio.timeout(15):
            async with stdio_client(options) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    for query, answer in (
                        ('ASK { <urn:web-demo:works> <urn:web-demo:status> "ready" }', True),
                        ('ASK { ent:Customer_Alpha a ent:VIPTier }', False),
                    ):
                        result = await session.call_tool("query_ontology", {"sparql": query})
                        assert not result.isError and result.structuredContent["boolean"] is answer

    asyncio.run(verify())
