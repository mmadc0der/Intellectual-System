import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from intellectual_system.ontology import ENT


def test_mcp_five_tools_and_stdio_roundtrip():
    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "intellectual_system.mcp_server"])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listing = await session.list_tools()
                tools = {tool.name: tool for tool in listing.tools}
                assert set(tools) == {
                    "query_ontology", "get_schema", "check_business_rule",
                    "explain_relationship", "resolve_entity",
                }
                assert tools["query_ontology"].inputSchema["required"] == ["sparql"]
                query = await session.call_tool("query_ontology", {"sparql": "ASK { ent:Customer_Beta a ent:Customer }"})
                assert not query.isError and query.structuredContent["boolean"] is True
                invalid = await session.call_tool("query_ontology", {"sparql": "LOAD <urn:nope>"})
                assert not invalid.isError and invalid.structuredContent["error"]["code"] == "query_not_allowed"
                matched = await session.call_tool("resolve_entity", {"mention": "VIP-клиент"})
                assert not matched.isError and matched.structuredContent == {"result": [str(ENT.VIPTier)]}
                schema = await session.call_tool("get_schema", {"context": "отгрузка"})
                assert not schema.isError and schema.structuredContent["classes"][0]["iri"] == str(ENT.Shipment)
                rule = await session.call_tool(
                    "check_business_rule",
                    {"rule_id": "high_risk", "context": {"shipment": str(ENT.Shipment_001), "threshold": 0.7}},
                )
                assert not rule.isError and rule.structuredContent["passed"] is True
                explanation = await session.call_tool(
                    "explain_relationship",
                    {"subject": str(ENT.Customer_Beta), "predicate": "rdf:type", "object": str(ENT.Customer)},
                )
                assert not explanation.isError and explanation.structuredContent["status"] == "inferred"

    async def bounded():
        async with asyncio.timeout(15):
            await run()

    asyncio.run(bounded())
