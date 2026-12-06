/* Native Cordis browser module for the pinned DSH Web build. No DOM injection. */
window.__ModuleLoader__.load({
  id: "@intellectual-system/dsh-ontology-ui",
  factory(require) {
    const {createElement: h, useEffect, useState, useSyncExternalStore} = require("react");
    const {Button, Tag} = require("@deepseek-ai/dsh-client-ui-primitives/client");
    const id = "@intellectual-system/dsh-ontology-ui";
    const kind = "isys-ontologies";
    const en = {
      title: "Ontologies", connected: "1 connected", unavailable: "0 connected",
      loading: "Checking graph…", error: "The local graph could not be reached.",
      demo: "Corporate demo ontology", local: "Local Turtle graph",
      refresh: "Refresh status", schema: "Schema preview", classes: "Classes", properties: "Properties",
      language: "Interface language", query: "SPARQL query", readOnly: "Read-only · SELECT or ASK", sample: "Use sample", run: "Run query",
      running: "Running query…", rows: "Rows", truncated: "Result limited by the server.",
      failed: "Query failed", yes: "True", no: "False", empty: "No matches.",
    };
    const ru = {
      title: "Онтологии", connected: "Подключено: 1", unavailable: "Подключено: 0",
      loading: "Проверка графа…", error: "Локальный граф недоступен.",
      demo: "Демонстрационная онтология компании", local: "Локальный Turtle-граф",
      refresh: "Обновить статус", schema: "Схема графа", classes: "Классы", properties: "Свойства",
      language: "Язык интерфейса", query: "Запрос SPARQL", readOnly: "Только чтение · SELECT или ASK", sample: "Подставить пример", run: "Выполнить",
      running: "Выполняется запрос…", rows: "Строки", truncated: "Результат ограничен сервером.",
      failed: "Ошибка запроса", yes: "Да", no: "Нет", empty: "Совпадений нет.",
    };
    let lang = navigator.language.toLowerCase().startsWith("ru") ? "ru" : "en";
    try { if (["en", "ru"].includes(localStorage.getItem("isys-native-language"))) lang = localStorage.getItem("isys-native-language"); } catch {}
    let state = { lang, phase: "loading", graph: null };
    let loading;
    const observers = new Set();
    function publish(next) {
      state = {...state, ...next};
      for (const listener of observers) listener();
    }
    function subscribe(listener) {
      observers.add(listener);
      return () => observers.delete(listener);
    }
    function useGraph() {
      const current = useSyncExternalStore(subscribe, () => state);
      useEffect(() => { if (state.phase === "loading") refresh(); }, []);
      return current;
    }
    function refresh() {
      if (loading) return loading;
      publish({phase: "loading"});
      loading = (async () => {
        try {
          const response = await fetch("/isys-ontology/state", {signal: AbortSignal.timeout(9000)});
          if (!response.ok) throw new Error();
          const graph = await response.json();
          if (graph.graph?.status !== "connected") throw new Error();
          publish({phase: "ready", graph});
        } catch { publish({phase: "unavailable", graph: null}); }
        finally { loading = undefined; }
      })();
      return loading;
    }
    function selectLanguage(next) {
      try { localStorage.setItem("isys-native-language", next); } catch {}
      publish({lang: next});
    }
    function label(item, language, fallback) {
      const labels = item.labels ?? [];
      return (labels.find(x => x.language === language)
        ?? labels.find(x => x.language === "en") ?? labels[0])?.value ?? fallback;
    }
    const button = (text, props) => h(Button, {size: "sm", ...props}, text);

    function Badge({open}) {
      const {lang, phase, graph} = useGraph();
      const t = lang === "ru" ? ru : en;
      const status = phase === "ready" ? t.connected : phase === "loading" ? t.loading : t.unavailable;
      return button(t.title + " · " + status, {
        className: "isys-onto-badge", icon: h(NavIcon, {size: 14}), onClick: open,
        title: graph ? label(graph.graph, lang, t[graph.graph.source]) : status,
      });
    }

    function Results({result, t}) {
      if (!result) return null;
      if (result.kind === "error" || result.error) {
        return h("p", {role: "alert", className: "isys-onto-error"}, t.failed + ": " + (result.error?.code ?? result.error ?? ""));
      }
      if (result.kind === "ask") return h("p", {role: "status"}, "ASK: " + (result.boolean ? t.yes : t.no));
      const {rows, variables, truncated} = result;
      if (!rows || !variables) return h("p", {role: "alert", className: "isys-onto-error"}, t.failed);
      return h("div", {className: "isys-onto-results"},
        h("p", {role: "status"}, (rows.length ? t.rows + ": " + rows.length : t.empty)
          + (truncated ? " " + t.truncated : "")),
        rows.length && variables.length ? h("table", null,
          h("thead", null, h("tr", null, variables.map(v => h("th", {key: v, scope: "col"}, v)))),
          h("tbody", null, rows.map((row, i) => h("tr", {key: i}, variables.map(v => {
            const term = row[v];
            return h("td", {key: v}, term ? (term.type === "bnode" ? "_:" : "") + term.value
              + (term.language ? " @" + term.language : "") : "∅");
          }))))) : null);
    }

    function Panel({full = false}) {
      const {lang, phase, graph} = useGraph();
      const t = lang === "ru" ? ru : en;
      const [query, setQuery] = useState(null);
      const [result, setResult] = useState(null);
      const [pending, setPending] = useState(false);
      const sparql = query ?? graph?.sampleQuery ?? "";
      async function run(event) {
        event.preventDefault();
        if (phase !== "ready" || !sparql.trim() || pending) return;
        setPending(true);
        setResult(null);
        try {
          const response = await fetch("/isys-ontology/query", {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({sparql}), signal: AbortSignal.timeout(9000),
          });
          setResult(await response.json());
        } catch { setResult({error: "graph_unavailable"}); }
        finally { setPending(false); }
      }
      const status = phase === "ready" ? t.connected : phase === "loading" ? t.loading : t.unavailable;
      return h("section", {className: "isys-onto-panel", "data-full": full || undefined, lang},
        h("div", {className: "isys-onto-content"},
          h("header", {className: "isys-onto-heading"},
            h(full ? "h1" : "h2", null, t.title),
            h("div", {className: "isys-onto-lang", role: "group", "aria-label": t.language},
              ...["en", "ru"].map(code => button(code.toUpperCase(), {key: code,
                "aria-pressed": lang === code, onClick: () => selectLanguage(code)})))),
          h("div", {className: "isys-onto-graph"},
            h("span", {className: "isys-onto-graph-icon"}, h(NavIcon, {size: 18})),
            h("div", {className: "isys-onto-graph-info"},
              graph && h("div", {className: "isys-onto-name"}, label(graph.graph, lang, t[graph.graph.source])),
              h("span", {role: "status"},
                h(Tag, {tone: phase === "ready" ? "success" : phase === "loading" ? "neutral" : "warning"}, status))),
            button(t.refresh, {onClick: refresh, disabled: phase === "loading" || pending})),
          phase === "unavailable" && h("p", {role: "alert", className: "isys-onto-error"}, t.error),
          graph && h("details", {className: "isys-onto-schema"}, h("summary", null, t.schema),
            h("div", {className: "isys-onto-schema-content"}, ...["classes", "properties"].map(key =>
              h("div", {key}, h("h3", null, t[key] + " (" + graph.schema[key].length + ")"),
                h("ul", null, graph.schema[key].slice(0, 12).map(item =>
                  h("li", {key: item.iri, title: item.iri}, label(item, lang, item.iri)))))))),
          graph && h("form", {onSubmit: run, className: "isys-onto-form"},
            h("label", null, h("span", {className: "isys-onto-query-heading"},
              h("span", null, t.query), h(Tag, {tone: "neutral"}, t.readOnly)),
              h("textarea", {rows: 9, spellCheck: false, value: sparql,
                onChange: e => setQuery(e.target.value)})),
            h("div", {className: "isys-onto-actions"},
              button(t.sample, {onClick: () => setQuery(graph.sampleQuery), disabled: pending}),
              button(t.run, {variant: "primary", type: "submit",
                disabled: phase !== "ready" || pending || !sparql.trim()}))),
          pending ? h("p", {role: "status"}, t.running) : h(Results, {result, t})));
    }

    function TabTitle() {
      const {lang} = useGraph();
      return h("span", null, (lang === "ru" ? ru : en).title);
    }

    function NavCount() {
      const {lang, phase} = useGraph();
      const t = lang === "ru" ? ru : en;
      const status = phase === "ready" ? t.connected : phase === "loading" ? t.loading : t.unavailable;
      return h("span", {className: "isys-onto-count", title: status, "aria-label": status},
        h(Tag, {tone: "neutral"}, phase === "ready" ? "1" : phase === "loading" ? "…" : "0"));
    }
    function NavIcon({size = 16}) {
      return h("svg", {width: size, height: size, viewBox: "0 0 24 24", fill: "none",
        stroke: "currentColor", strokeWidth: 1.5, "aria-hidden": true},
      h("path", {d: "M12 2.8 3 8l9 5.2L21 8l-9-5.2ZM3 12l9 5.2 9-5.2M3 16l9 5.2 9-5.2"}));
    }

    return {
      inject: ["slots", "sidebarRight", "sidebarRightTabs", "locale"],
      apply(ctx) {
        const ns = "isysOntology";
        ctx.effect(() => ctx.locale.register(ns, {en: {title: en.title}, ru: {title: ru.title}}),
          "isys.ontology.locale");
        const nativeLabel = ctx.locale.bind(ns);
        const title = () => (state.lang === "ru" ? ru : en).title;
        ctx.effect(() => ctx.sidebarRightTabs.register({
          id, kind, title, guide: [{id: kind, order: 80, title}],
        }), "isys.ontology.tab");
        function contribute(name, key, component) {
          ctx.effect(() => ctx.slots.inject(name, () => ctx.slots.register({name, ...key}, component)), name);
        }
        contribute("main", {key: id}, () => h(Panel, {full: true}));
        contribute("sidebar.panellist", {id, order: 20, locale: ns, label: () => nativeLabel("title")}, NavIcon);
        contribute("sidebar.panellist.trailing", {id}, NavCount);
        contribute("sidebar.right.pane.tab", {key: id}, Panel);
        contribute("sidebar.right.pane.tab.title", {key: id}, TabTitle);
        contribute("conversation.session.header.actions", {id, order: 90},
          () => h(Badge, {open: () => ctx.sidebarRight.openTab(kind)}));
      },
    };
  },
  meta: () => ({stylesheets: {"ontology.css": {text: () => `
    .isys-onto-badge { white-space: nowrap; }
    .isys-onto-count { display: inline-flex; }
    .isys-onto-panel {
      box-sizing: border-box; width: 100%; height: 100%; min-width: 0; overflow: auto;
      color: var(--dsw-alias-label-primary); background: var(--dsw-alias-bg-base);
      font-size: 14px; line-height: 1.6; overflow-wrap: anywhere;
      scrollbar-gutter: stable;
    }
    .isys-onto-content { box-sizing: border-box; width: 100%; padding: 16px; }
    .isys-onto-panel[data-full] .isys-onto-content {
      max-width: calc(960px + 2 * clamp(24px, 4vw, 48px)); margin-inline: auto;
      padding: 28px clamp(24px, 4vw, 48px) 48px;
    }
    html[data-platform="darwin"] .isys-onto-panel[data-full] .isys-onto-content {
      padding-top: calc(28px + var(--dsh-frame-top-clearance, 0px));
    }
    .isys-onto-heading, .isys-onto-query-heading {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px;
    }
    .isys-onto-heading { margin-bottom: 16px; }
    [data-full] .isys-onto-heading { margin-bottom: 24px; }
    .isys-onto-heading h1 { font-size: 20px; line-height: 28px; font-weight: 500; margin: 0; }
    .isys-onto-heading h2 { font-size: 16px; line-height: 24px; font-weight: 500; margin: 0; }
    .isys-onto-lang { display: flex; gap: 4px; }
    .isys-onto-lang button[aria-pressed="true"] { background: var(--dsw-alias-interactive-bg-active); }
    .isys-onto-graph, .isys-onto-schema, .isys-onto-form {
      border: 1px solid var(--dsw-alias-border-l3); border-radius: var(--dsw-radius-md);
    }
    .isys-onto-graph { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; padding: 12px; }
    .isys-onto-graph-icon {
      display: grid; place-items: center; flex: none; width: 36px; height: 36px;
      border-radius: var(--dsw-radius-sm); background: var(--dsw-alias-bg-module-platform);
      color: var(--dsw-alias-state-business-primary);
    }
    .isys-onto-graph-info { flex: 1 1 120px; min-width: 0; }
    .isys-onto-name { font-weight: 500; margin-bottom: 3px; }
    .isys-onto-schema { margin-block: 12px 20px; }
    .isys-onto-schema summary { cursor: pointer; color: var(--dsw-alias-label-secondary); padding: 8px 12px; }
    .isys-onto-schema summary:hover { background: var(--dsw-alias-interactive-bg-hover); border-radius: inherit; }
    .isys-onto-schema-content {
      border-top: 1px solid var(--dsw-alias-border-l3); display: grid; gap: 12px;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 180px), 1fr)); padding: 12px;
    }
    .isys-onto-schema-content h3 { font-size: 13px; font-weight: 500; margin: 0 0 4px; }
    .isys-onto-schema-content ul {
      font-size: 13px; color: var(--dsw-alias-label-secondary); margin: 0; padding-inline-start: 16px; list-style: disc;
    }
    .isys-onto-query-heading { padding: 10px 12px; font-weight: 500; }
    .isys-onto-panel textarea {
      display: block; box-sizing: border-box; width: 100%; resize: vertical;
      color: var(--dsw-alias-label-primary); background: var(--dsw-alias-bg-layer-1);
      font: 13px/1.6 var(--dsh-font-family-code, monospace);
      border: 0; border-block: 1px solid var(--dsw-alias-border-l3); padding: 10px 12px;
    }
    .isys-onto-panel textarea:focus-visible { outline: 2px solid var(--dsw-focus-ring-color); outline-offset: -2px; }
    .isys-onto-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; padding: 8px 12px; }
    .isys-onto-results { overflow: auto; margin-top: 16px; }
    .isys-onto-results table { width: 100%; border-collapse: collapse; }
    .isys-onto-results p, .isys-onto-results th { color: var(--dsw-alias-label-secondary); }
    .isys-onto-results td, .isys-onto-results th {
      text-align: start; border-bottom: 1px solid var(--dsw-alias-border-l3); padding: 6px 12px;
    }
    .isys-onto-error { color: var(--dsw-alias-state-error-primary); }
  `}}}),
});
