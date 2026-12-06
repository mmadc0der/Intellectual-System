# Local DeepSeek Harness Web

[Русская версия](web.ru.md) · [Project README](../README.md)

From the repository root, with Python and uv installed:

~~~powershell
uv sync --locked --extra dsh
uv run --locked --extra dsh isys-web
~~~

This starts **native DeepSeek Harness Web** on `127.0.0.1:3080` with a repo-local Cordis UI plugin. Click **Ontologies** in the left navigation to open the native page, even before starting a chat. In a chat, click **Ontologies · 1 connected** to open the same controls in a tab beside the conversation. The counts show graphs ready for this launch, not model or MCP request health. The old companion at `127.0.0.1:3081` remains available as a fallback.

The launcher keeps Harness state and settings in the repository’s ignored `.dsh/ontology-web/` directory. It does not install a user-wide plugin or edit your existing DSH profile. Stop both servers with **Ctrl+C**.

## Check the graph without an API key

1. Open the URL printed by the launcher. Dismiss the optional **Get started** model sign-in prompt and click **Ontologies** in the left navigation. No workspace or model credentials are needed to open this page.
2. The tab shows the active graph. Switch **EN / RU** to change the plugin language, and expand **Schema preview** to see a sample of classes and properties.
3. Press **Run query**. The demo graph returns shipment IDs **S-001** and **S-003**. For your own checks use a local SPARQL `SELECT` or `ASK`. Neither interface can modify the graph. The native tab uses the Harness sign-in session and does not send queries to a model.

## Try a question in the native UI

1. Open the URL launched or printed by DeepSeek Harness. The startup URL can contain a local sign-in token; do not share it. Use `--no-open` to print the URL instead of opening a browser.
2. If the UI asks for a workspace, add the current repository directory. Create a chat with the **Ontology Research** preset. The root agent uses one **Ontology Retriever** child, which has the five ontology MCP tools.
3. For a live model, configure a key in **Settings → Models** or provide your compatible endpoint in the terminal before launch. The panel itself does not send anything to an LLM.
4. Ask: `Which VIP shipment IDs have a risk score strictly greater than 0.7?` With a correctly grounded query, expect **S-001** and **S-003**, not S-002 at the threshold.

## Load a different graph or change the ports

~~~powershell
uv run --locked --extra dsh isys-web --ontology .\my-ontology.ttl --port 4080 --widget-port 4081
~~~

One trusted local Turtle graph is loaded per launch and shared by the panel and the MCP child. Restart to switch graphs or pick up edits. The panel has no upload or remote-endpoint controls. The dedicated shipment business rule still assumes the demo schema; generic schema inspection and SPARQL do not. For a private graph, do not use hosted model chat unless you are authorized to send questions and tool results to that provider.

The plugin uses the pinned [Harness client module loader](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.3-alpha.3/docs/subsystems/client-modules.md) and [right sidebar registry](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.3-alpha.3/docs/subsystems/sidebar-right.md), without a Node install or edits to DSH itself. This is a plugin for the local Web launcher, not the standalone Desktop app.

Run protocol and integration checks with `uv run --locked --extra dsh pytest -q`. The shipped Web profile entry point is documented in [DeepSeek Harness CLI help](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.2.3-alpha.3/docs/cli-help.md#dsh-web).
