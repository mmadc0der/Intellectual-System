"use strict";

const copy = {
  en: {
    eyebrow: "DSH WEB / LOCAL EXPERIMENT", title: "Ontologies",
    subtitle: "Inspect the active graph, preview its schema, and try a read-only query.",
    native: "Open DSH Web", graphs: "Connected graphs", loading: "Loading…",
    schema: "Schema preview", classes: "Classes", properties: "Properties",
    graphDemo: "Corporate demo ontology", graphLocal: "Local Turtle graph",
    sourceDemo: "Bundled synthetic fixture", sourceLocal: "Chosen at launch",
    connected: "Connected", query: "Test query",
    queryHelp: "Run the sample or enter a local SPARQL SELECT or ASK query.",
    editor: "SPARQL query", run: "Run query", sample: "Use sample", running: "Running query…",
    footer: "Read-only experiment · one graph per launch · loopback only",
    stateError: "Could not load the local graph.",
    noTerms: "No named terms were found.", noRows: "Query completed. No matching rows.",
    rows: "Rows", truncated: "Result truncated at the server limit.",
    true: "True", false: "False", solution: "Solution", bound: "Matched",
    query_not_allowed: "Only local SELECT and ASK are allowed. Do not use SERVICE, FROM, FROM NAMED or GRAPH.",
    invalid_query: "Invalid SPARQL query. Check the syntax.",
    query_too_large: "The query is too large.", timeout: "The query reached its time limit.",
    busy: "The server is busy. Try again shortly.",
    query_error: "The local graph could not evaluate this query.",
    genericError: "The query could not be completed.",
  },
  ru: {
    eyebrow: "DSH WEB / ЛОКАЛЬНЫЙ ЭКСПЕРИМЕНТ", title: "Онтологии",
    subtitle: "Посмотрите активный граф и его схему, затем выполните запрос без изменения данных.",
    native: "Открыть DSH Web", graphs: "Подключённые графы", loading: "Загрузка…",
    schema: "Схема графа", classes: "Классы", properties: "Свойства",
    graphDemo: "Демонстрационная онтология компании", graphLocal: "Локальный Turtle-граф",
    sourceDemo: "Встроенные синтетические данные", sourceLocal: "Граф выбран при запуске",
    connected: "Подключён", query: "Проверка запроса",
    queryHelp: "Запустите пример или введите локальный SPARQL-запрос SELECT или ASK.",
    editor: "Запрос SPARQL", run: "Выполнить", sample: "Подставить пример", running: "Выполняется запрос…",
    footer: "Только чтение · один граф на запуск · локальный доступ",
    stateError: "Не удалось загрузить локальный граф.",
    noTerms: "Именованных элементов нет.", noRows: "Запрос выполнен. Совпадений нет.",
    rows: "Строки", truncated: "Результат ограничен сервером.",
    true: "Да", false: "Нет", solution: "Результат", bound: "Совпадение",
    query_not_allowed: "Разрешены только локальные SELECT и ASK. Не используйте SERVICE, FROM, FROM NAMED и GRAPH.",
    invalid_query: "Некорректный запрос SPARQL. Проверьте синтаксис.",
    query_too_large: "Запрос слишком большой.", timeout: "Время выполнения запроса истекло.",
    busy: "Сервер занят. Повторите запрос чуть позже.",
    query_error: "Не удалось выполнить этот запрос к локальному графу.",
    genericError: "Не удалось выполнить запрос.",
  },
};

const $ = (id) => document.getElementById(id);
let language = navigator.language.toLowerCase().startsWith("ru") ? "ru" : "en";
try {
  const saved = localStorage.getItem("isys-widget-language");
  if (saved === "ru" || saved === "en") language = saved;
} catch (_) { /* A browser may disable localStorage. */ }
let state;
let stateFailed = false;
let lastResult;
let pending = false;
const t = (key) => copy[language][key];
const node = (tag, text, className) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
};

function preferredLabel(item, fallback = "") {
  const labels = item.labels ?? [];
  return (labels.find((label) => label.language === language)
    ?? labels.find((label) => label.language === "en")
    ?? labels[0])?.value ?? item.iri?.split(/[/#]/).pop() ?? fallback;
}

function renderState() {
  const alert = $("stateError");
  alert.hidden = !stateFailed;
  if (stateFailed) alert.textContent = t("stateError");
  if (!state) return;
  const graph = state.graph.source === "local";
  const details = node("div");
  details.append(node("p", preferredLabel(state.graph, t(graph ? "graphLocal" : "graphDemo")), "graph-title"),
    node("p", t(graph ? "sourceLocal" : "sourceDemo"), "graph-detail"));
  const row = node("li");
  row.append(details, node("span", t("connected"), "badge"));
  $("graphs").replaceChildren(row);
  $("graph-count").textContent = "1";

  const schema = $("schema");
  schema.replaceChildren();
  for (const key of ["classes", "properties"]) {
    const group = node("div");
    const items = state.schema[key];
    group.append(node("h3", t(key) + " (" + items.length + ")"));
    if (!items.length) group.append(node("p", t("noTerms"), "muted"));
    const terms = node("ul", undefined, "schema-items");
    for (const item of items) {
      const row = node("li");
      row.append(node("span", preferredLabel(item), "schema-label"), node("code", item.iri, "schema-iri"));
      terms.append(row);
    }
    group.append(terms);
    schema.append(group);
  }

  if (state.webUrl) {
    const back = $("native");
    // The target originates in local startup configuration; verify again at use.
    try {
      const target = new URL(state.webUrl);
      if (target.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(target.hostname)
          && !target.username && !target.password && !target.search && !target.hash) {
        back.href = target.href;
        back.hidden = false;
      }
    } catch (_) { /* No valid native link. */ }
  }
}

function termText(value) {
  if (!value) return "∅";
  if (value.language) return value.value + " @" + value.language;
  if (value.datatype) return value.value + " ^^" + value.datatype.split("#").pop();
  return value.type === "bnode" ? "_:" + value.value : value.value;
}

function renderResult() {
  const status = $("query-status");
  const results = $("results");
  status.textContent = "";
  results.replaceChildren();
  if (pending) {
    status.textContent = t("running");
    return;
  }
  if (!lastResult) return;
  const {kind, rows, variables, boolean, error, truncated} = lastResult;
  if (error || kind === "error") {
    const code = error?.code ?? error;
    status.append(node("span", t(code) ?? t("genericError"), "alert"));
    return;
  }
  if (kind === "ask") {
    status.textContent = "ASK: " + t(String(boolean));
    return;
  }
  if (!rows.length) {
    status.textContent = truncated ? t("truncated") : t("noRows");
    return;
  }
  status.textContent = t("rows") + ": " + rows.length + (truncated ? " · " + t("truncated") : "");
  const table = node("table");
  const head = node("thead");
  const headers = node("tr");
  for (const name of variables.length ? variables : [t("solution")]) {
    const header = node("th", name);
    header.scope = "col";
    headers.append(header);
  }
  head.append(headers);
  table.append(head);
  const body = node("tbody");
  for (const row of rows) {
    const tr = node("tr");
    for (const value of variables.length ? variables.map((v) => termText(row[v])) : [t("bound")]) {
      tr.append(node("td", value));
    }
    body.append(tr);
  }
  table.append(body);
  results.append(table);
}

function setLanguage(next) {
  language = next;
  document.documentElement.lang = next;
  document.title = t("title") + " · DSH Web";
  for (const el of document.querySelectorAll("[data-text]")) el.textContent = t(el.dataset.text);
  for (const el of document.querySelectorAll("[data-language]")) {
    el.setAttribute("aria-pressed", String(el.dataset.language === next));
  }
  try { localStorage.setItem("isys-widget-language", next); } catch (_) { /* optional preference */ }
  renderState();
  renderResult();
}

for (const el of document.querySelectorAll("[data-language]")) {
  el.addEventListener("click", () => setLanguage(el.dataset.language));
}
$("sample").addEventListener("click", () => {
  if (!state) return;
  $("sparql").value = state.sampleQuery;
  $("sparql").focus();
});
$("query-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending || !state) return;
  pending = true;
  $("run").disabled = true;
  renderResult();
  try {
    const response = await fetch("/api/query", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({sparql: $("sparql").value}),
    });
    lastResult = await response.json();
  } catch (_) {
    lastResult = {error: "genericError"};
  } finally {
    pending = false;
    $("run").disabled = false;
    renderResult();
  }
});

setLanguage(language);
fetch("/api/state")
  .then((response) => {
    if (!response.ok) throw new Error("state unavailable");
    return response.json();
  })
  .then((value) => {
    state = value;
    $("sparql").value = state.sampleQuery;
    $("run").disabled = $("sample").disabled = false;
    renderState();
  })
  .catch(() => {
    stateFailed = true;
    $("graphs").replaceChildren();
    $("schema").replaceChildren();
    renderState();
  });
