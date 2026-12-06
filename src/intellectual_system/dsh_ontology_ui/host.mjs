// Expose only the launcher-owned graph operations through the native Web login.
import { request } from "node:http";

export const inject = ["webServer"];
const bodyLimit = 8 * 16_384;
const statePath = "/isys-ontology/state";
const queryPath = "/isys-ontology/query";

function reply(res, status, body) {
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
  });
  res.end(body);
}

function forward(res, port, path, body) {
  return new Promise((resolve) => {
    const headers = { "Accept": "application/json" };
    if (body) {
      headers["Content-Type"] = "application/json";
      headers["Content-Length"] = body.length;
      headers.Origin = "http://127.0.0.1:" + port;
    }
    const upstream = request({ hostname: "127.0.0.1", port, path,
      method: body ? "POST" : "GET", headers, agent: false }, (incoming) => {
      res.writeHead(incoming.statusCode, {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
      });
      incoming.on("error", () => res.destroy());
      incoming.pipe(res);
    });
    upstream.on("error", () => {
      if (!res.headersSent && !res.destroyed) reply(res, 503, '{"error":"graph_unavailable"}');
      else res.destroy();
    });
    res.once("close", () => { upstream.destroy(); resolve(); });
    upstream.setTimeout(8000, () => upstream.destroy());
    upstream.end(body);
  });
}

export function apply(ctx, { port }) {
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Invalid ontology port");
  ctx.effect(() => ctx.webServer.register({
    kind: "exact", path: statePath, auth: "required",
    async handler(req, res) {
      if (req.method !== "GET") return reply(res, 405, '{"error":"method_denied"}');
      await forward(res, port, "/api/state");
    },
  }), "isys.ontology.state");
  ctx.effect(() => ctx.webServer.register({
    kind: "exact", path: queryPath, auth: "required",
    async handler(req, res) {
      if (req.method !== "POST") return reply(res, 405, '{"error":"method_denied"}');
      if (req.headers.origin !== ctx.webServer.getOrigin()) {
        return reply(res, 403, '{"error":"origin_denied"}');
      }
      if (!/^application\/json(?:\s*;|$)/i.test(req.headers["content-type"] ?? "")) {
        return reply(res, 415, '{"error":"expected_json"}');
      }
      const length = req.headers["content-length"];
      if (!/^\d{1,8}$/.test(length ?? "") || req.headers["transfer-encoding"]) {
        return reply(res, 400, '{"error":"invalid_body"}');
      }
      if (Number(length) > bodyLimit) return reply(res, 413, '{"error":"query_too_large"}');
      const chunks = [];
      let size = 0;
      req.setTimeout(8000, () => req.destroy());
      try {
        for await (const chunk of req) {
          size += chunk.length;
          if (size > bodyLimit) return reply(res, 413, '{"error":"query_too_large"}');
          chunks.push(chunk);
        }
      } catch {
        if (!res.destroyed) reply(res, 400, '{"error":"invalid_body"}');
        return;
      }
      await forward(res, port, "/api/query", Buffer.concat(chunks));
    },
  }), "isys.ontology.query");
}
