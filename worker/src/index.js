// Veglia · Cloudflare Worker edition.
// Same endpoints as veglia_server.py so the Android companion app and the
// MCP plugin talk to it unchanged. State lives in a single KV namespace.

const VERSION = "0.7.0-worker";
const ACTIVITY_WINDOW_MS = 2 * 60 * 60 * 1000;
const ACTIVITY_MAX = 15;
const MAX_UPLOAD_BYTES = 31 * 1024 * 1024;

async function kvGet(env, key, fallback) {
  const raw = await env.VEGLIA_KV.get(key);
  if (raw === null) return fallback;
  try { return JSON.parse(raw); } catch { return fallback; }
}
async function kvPut(env, key, value) {
  await env.VEGLIA_KV.put(key, JSON.stringify(value));
}

function json(status, payload) {
  return new Response(JSON.stringify(payload), {
    status, headers: { "Content-Type": "application/json; charset=utf-8" }
  });
}
function tokenOk(env, url, headers) {
  const q = new URL(url).searchParams;
  const have = q.get("token") || headers.get("X-Auth-Token") || "";
  const want = env.VEGLIA_TOKEN || "";
  return want.length > 0 && have === want;
}

export default {
  async fetch(request, env) {
    const u = new URL(request.url);
    const p = u.pathname;
    const h = request.headers;

    if (p === "/" || p === "/health") {
      return json(200, { ok: true, service: "veglia", version: VERSION });
    }
    if (p === "/phone/poll" && request.method === "GET") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      const q = await kvGet(env, "commands", []);
      const cmd = q.shift(); await kvPut(env, "commands", q);
      return json(200, cmd || { command: null });
    }
    if (p === "/phone/peek-enqueue" && request.method === "POST") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      const q = await kvGet(env, "commands", []);
      q.push({ action: "peek" }); await kvPut(env, "commands", q);
      return json(200, { ok: true });
    }
    if (p === "/phone/summon" && request.method === "POST") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      const q = await kvGet(env, "commands", []);
      q.unshift({ action: "summon" }); await kvPut(env, "commands", q);
      return json(200, { ok: true, action: "summon" });
    }
    if (p === "/phone/message-enqueue" && request.method === "POST") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      let text = ""; try { text = (JSON.parse(await request.text()).text || "").trim(); } catch {}
      if (!text) return json(400, { error: "missing text" });
      if (text.length > 500) text = text.slice(0, 500);
      const q = await kvGet(env, "commands", []);
      q.push({ action: "message", text }); await kvPut(env, "commands", q);
      return json(200, { ok: true });
    }
    if (p === "/phone/activity" && request.method === "POST") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      let b = {}; try { b = JSON.parse(await request.text()); } catch {}
      const entry = { ts: Date.now(), app: String(b.app || "unknown"), event: String(b.event || "switch") };
      const cutoff = entry.ts - ACTIVITY_WINDOW_MS;
      const list = await kvGet(env, "activity", []);
      list.push(entry);
      const kept = list.filter(e => e.ts >= cutoff).slice(-ACTIVITY_MAX);
      await kvPut(env, "activity", kept);
      return json(200, { ok: true });
    }
    if (p === "/phone/activity" && request.method === "GET") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      return json(200, { ok: true, events: await kvGet(env, "activity", []) });
    }
    if (p === "/phone/screenshot" && request.method === "POST") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      const body = await request.arrayBuffer();
      if (body.byteLength > MAX_UPLOAD_BYTES) return json(413, { error: "too large" });
      if (body.byteLength < 100) return json(400, { error: "no image" });
      await env.VEGLIA_KV.put("latest", body, { type: "bytes", expirationTtl: 600 });
      return json(200, { ok: true });
    }
    if (p === "/phone/screenshot" && request.method === "GET") {
      if (!tokenOk(env, u, h)) return json(403, { error: "bad token" });
      const data = await env.VEGLIA_KV.get("latest", { type: "bytes" });
      if (!data) return json(404, { error: "no screenshot yet" });
      const hdr = new Uint8Array(data.slice(0, 8));
      const png = hdr[0] === 0x89 && hdr[1] === 0x50 && hdr[2] === 0x4e && hdr[3] === 0x47;
      return new Response(data, { headers: { "Content-Type": png ? "image/png" : "image/jpeg" } });
    }
    return json(404, { error: "not found" });
  },
};
